"""Watching wiki articles: who watches, who is told what, the button and reading."""

from http import HTTPStatus

import pytest
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models import QuerySet
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from notifications.models import Notification
from notifications.services import for_display, message, unread, url, visible
from tests.wiki.watch.conftest import (
    add_image,
    add_revision,
    attach,
    delete_file,
    replace_file,
)
from wiki.models import Article, URLPath
from wiki.plugins.watch import handlers, notifications, services
from wiki.plugins.watch.models import ArticleWatch
from wiki.plugins.watch.notifications import KIND, Action

pytestmark = pytest.mark.django_db


def watch_url(article):
    """The article's watch plugin page, which the button posts to."""
    return reverse("wiki:plugin", kwargs={"slug": "watch", "article_id": article.pk})


def told(user):
    return list(Notification.objects.filter(recipient=user, kind=KIND))


def only_notification(user):
    [notification] = told(user)
    return notification


# Who watches.


def test_creating_an_article_watches_it(article, author):
    assert services.is_watching(author, article)


def test_editing_an_article_watches_it(article, editor, on_commit):
    add_revision(article, editor)

    assert services.is_watching(editor, article)


def test_deleting_an_article_does_not_watch_it(article, editor, on_commit):
    add_revision(article, editor, deleted=True)

    assert not services.is_watching(editor, article)


def test_watch_and_unwatch(article, editor):
    assert services.watch(editor, article) is True
    assert services.watch(editor, article) is False
    assert ArticleWatch.objects.filter(user=editor).count() == 1
    assert services.unwatch(editor, article) is True
    assert services.unwatch(editor, article) is False


# Who is told what.


def test_watchers_are_told_of_an_edit_but_not_its_author(article, author, editor, on_commit):
    add_revision(article, editor)

    notification = only_notification(author)
    assert notification.actor == editor
    assert notification.target == article
    assert notification.data == {"action": Action.EDITED, "title": "Editing Guide", "count": 1}
    assert message(notification) == "editor edited Editing Guide."
    assert url(notification) == f"/wiki/{article.pk}/"
    assert not told(editor)


def test_creating_an_article_tells_nobody(root, author, editor, on_commit):
    services.watch(editor, root.article)

    URLPath.create_urlpath(root, "new", title="New", content="x", user=author)

    assert not Notification.objects.exists()


def test_inactive_watchers_are_not_told(article, author, editor, on_commit):
    author.is_active = False
    author.save()

    add_revision(article, editor)

    assert not told(author)


def test_watchers_who_cannot_read_it_are_not_told(article, author, editor, create_user, on_commit):
    outsider = create_user()
    services.watch(outsider, article)
    article.other_read = False
    article.save()

    add_revision(article, author)

    assert not told(outsider)


def test_nothing_is_sent_until_the_change_commits(article, author, editor):
    add_revision(article, editor)

    assert not told(author)


@pytest.mark.parametrize(
    ("deleted_before", "action", "text"),
    [
        (False, Action.DELETED, "editor deleted Editing Guide."),
        (True, Action.RESTORED, "editor restored Editing Guide."),
    ],
)
def test_deleting_and_restoring(article, author, editor, committing, deleted_before, action, text):
    article.owner = author
    article.save()
    if deleted_before:
        add_revision(article, editor, deleted=True)
    Notification.objects.all().delete()

    with committing():
        add_revision(article, editor, deleted=not deleted_before)

    notification = only_notification(author)
    assert notification.data["action"] == action
    assert message(notification) == text


def test_a_deletion_is_told_only_to_those_who_may_still_read_it(
    article, author, editor, create_user, committing
):
    # A deleted article can be read only by those who may delete it: here its owner.
    reader = create_user()
    services.watch(reader, article)
    article.owner = author
    article.other_write = False
    article.save()

    with committing():
        add_revision(article, editor, deleted=True)

    assert not told(reader)
    assert only_notification(author).data["action"] == Action.DELETED


def test_a_restoration_is_told_to_those_who_may_read_it_again(
    article, author, editor, create_user, committing
):
    reader = create_user()
    services.watch(reader, article)
    article.owner = author
    article.other_write = False
    article.save()
    add_revision(article, author, deleted=True)

    with committing():
        add_revision(article, author, deleted=False)

    assert only_notification(reader).data["action"] == Action.RESTORED


def test_a_rename_is_told_with_the_new_title(article, author, editor, committing):
    with committing():
        add_revision(article, editor, title="Style Guide")

    notification = only_notification(author)
    # Stored too: the fallback once the article is gone.
    assert notification.data["title"] == "Style Guide"
    assert message(notification) == "editor edited Style Guide."


def test_a_failure_to_tell_watchers_does_not_stop_the_change(
    article, author, editor, on_commit, monkeypatch, caplog
):
    def fail(*args, **kwargs):
        raise RuntimeError("notifications down")

    monkeypatch.setattr(notifications, "notify_watchers", fail)

    revision = add_revision(article, editor)

    article.refresh_from_db()
    assert article.current_revision == revision
    assert "Telling the watchers of article" in caplog.text


def test_locking_an_article_tells_nobody_and_watches_nothing(article, author, editor, on_commit):
    add_revision(article, editor, content=article.current_revision.content, locked=True)

    assert not told(author)
    assert not services.is_watching(editor, article)


def test_watches_are_locked_while_watchers_are_told(
    article, author, editor, on_commit, django_capture_on_commit_callbacks
):
    with CaptureQueriesContext(connection) as queries:
        add_revision(article, editor)

    [lock] = [
        q["sql"]
        for q in queries.captured_queries
        if "FOR UPDATE" in q["sql"] and "wiki_watch_articlewatch" in q["sql"]
    ]
    assert 'OF "wiki_watch_articlewatch"' in lock


def test_attaching_replacing_and_deleting_a_file(article, author, editor, on_commit):
    attachment = attach(article, editor)
    notification = only_notification(author)
    assert notification.data["action"] == Action.FILE_ADDED
    assert message(notification) == "editor attached notes.txt to Editing Guide."
    notification.read_at = notification.created_on
    notification.save()

    replace_file(attachment, editor)
    replaced = Notification.objects.get(recipient=author, read_at__isnull=True)
    assert message(replaced) == "editor replaced notes.txt on Editing Guide."
    replaced.delete()

    delete_file(attachment, editor)
    deleted = Notification.objects.get(recipient=author, read_at__isnull=True)
    assert message(deleted) == "editor deleted notes.txt from Editing Guide."


def test_a_shared_file_tells_the_watchers_of_every_article_using_it(
    root, article, author, editor, create_user, on_commit
):
    other = URLPath.create_urlpath(root, "other", title="Other Page", content="x").article
    other_watcher = create_user(username="other_watcher")
    services.watch(other_watcher, other)
    attachment = attach(article, editor)
    attachment.articles.add(other)
    Notification.objects.all().delete()

    replace_file(attachment, editor)

    assert message(only_notification(author)) == "editor replaced notes.txt on Editing Guide."
    assert message(only_notification(other_watcher)) == ("editor replaced notes.txt on Other Page.")


def test_adding_an_image(article, author, editor, on_commit):
    add_image(article, editor)

    notification = only_notification(author)
    assert message(notification) == "editor added an image to Editing Guide."


# One unread notification per article.


def test_changes_collect_in_one_unread_notification(
    article, author, editor, create_user, on_commit
):
    other = create_user(username="other")
    add_revision(article, editor)
    first = only_notification(author)
    first.emailed_at = first.created_on
    first.save()

    add_revision(article, other)
    attach(article, editor)

    notification = only_notification(author)
    assert notification.pk == first.pk
    assert notification.actor == editor
    assert notification.data["count"] == 3
    assert notification.data["action"] == Action.FILE_ADDED
    assert notification.created_on > first.created_on
    # Emailed again, in the next digest.
    assert notification.emailed_at is None
    assert message(notification) == (
        "Editing Guide has changed 3 times since you last looked, most recently by editor."
    )


def test_a_change_after_reading_sends_a_new_one(article, author, editor, client_for, on_commit):
    add_revision(article, editor)
    client_for(author).get(reverse("wiki:get", kwargs={"article_id": article.pk}))

    add_revision(article, editor)

    assert len(told(author)) == 2
    assert unread(author).count() == 1


# Showing and reading.


def test_hidden_once_it_cannot_be_read(article, author, editor, create_user, on_commit):
    reader = create_user()
    services.watch(reader, article)
    add_revision(article, editor)
    assert visible(reader).count() == 1

    article.other_read = False
    article.save()

    assert not visible(reader).exists()


def test_hidden_once_the_article_is_deleted_from_those_who_cannot_read_it(
    article, author, editor, create_user, on_commit
):
    reader = create_user()
    services.watch(reader, article)
    article.owner = author
    article.other_write = False
    article.save()
    add_revision(article, editor)
    assert visible(reader).count() == 1

    add_revision(article, author, deleted=True)

    # The reader may no longer read it; its owner, who may delete it, still sees theirs.
    assert not visible(reader).exists()
    assert visible(author).count() == 1


def test_opening_a_deleted_article_reads_its_notifications(
    article, author, editor, client_for, on_commit
):
    article.owner = author
    article.save()
    add_revision(article, editor, deleted=True)
    assert unread(author).count() == 1

    response = client_for(author).get(
        reverse("wiki:get", kwargs={"article_id": article.pk}), follow=True
    )

    assert response.redirect_chain[-1][0] == reverse("wiki:deleted", kwargs={"path": "guide/"})
    assert not unread(author).exists()


def test_purging_an_article_deletes_its_notifications(article, author, editor, on_commit):
    add_revision(article, editor)

    article.delete()

    assert not told(author)
    assert not ArticleWatch.objects.exists()


def test_listing_takes_the_same_queries_however_many(
    root, author, editor, on_commit, django_assert_num_queries
):
    for slug in ("a", "b", "c"):
        page = URLPath.create_urlpath(root, slug, title=slug.upper(), content="x", user=author)
        add_revision(page.article, editor)
    list(for_display(visible(author)))

    # The notifications with their actors, then the articles with their revisions.
    with django_assert_num_queries(2):
        texts = sorted(message(n) for n in for_display(visible(author)))

    assert texts == ["editor edited A.", "editor edited B.", "editor edited C."]


def test_opening_the_article_reads_its_notifications(
    article, author, editor, root, client_for, on_commit
):
    add_revision(article, editor)
    add_revision(root.article, editor)
    services.watch(author, root.article)
    add_revision(root.article, editor)

    response = client_for(author).get(reverse("wiki:get", kwargs={"path": "guide/"}))

    assert response.status_code == HTTPStatus.OK
    assert [n.target for n in unread(author)] == [root.article]


def test_a_prefetch_reads_nothing(article, author, editor, client_for, on_commit):
    add_revision(article, editor)

    client_for(author).get(
        reverse("wiki:get", kwargs={"article_id": article.pk}), HTTP_SEC_PURPOSE="prefetch"
    )

    assert unread(author).count() == 1


def test_the_notifications_page_lists_them(article, author, editor, client_for, on_commit):
    add_revision(article, editor)

    response = client_for(author).get(reverse("notifications:list"))

    content = response.content.decode()
    assert "editor edited Editing Guide." in content
    assert f'href="/wiki/{article.pk}/"' in content


# The button.


def test_the_button_shows_whether_you_watch_it(article, author, editor, client_for):
    path = reverse("wiki:get", kwargs={"path": "guide/"})

    assert "Unwatch" in client_for(author).get(path).content.decode()
    content = client_for(editor).get(path).content.decode()
    assert "Unwatch" not in content
    assert 'value="watch"' in content


def test_no_button_for_anonymous_users(article, client):
    response = client.get(reverse("wiki:get", kwargs={"path": "guide/"}))

    assert watch_url(article) not in response.content.decode()


def test_watching_and_unwatching_from_the_button(article, editor, client_for):
    client = client_for(editor)
    url = watch_url(article)

    response = client.post(url, {"action": "watch", "next": "/wiki/guide/"})

    assert response.status_code == HTTPStatus.FOUND
    assert response.url == "/wiki/guide/"
    assert services.is_watching(editor, article)

    client.post(url, {"action": "unwatch"})

    assert not services.is_watching(editor, article)


def test_an_unsafe_next_goes_to_the_article(article, editor, client_for):
    response = client_for(editor).post(
        watch_url(article),
        {"action": "watch", "next": "https://evil.example/"},
    )

    assert response.url == reverse("wiki:get", kwargs={"article_id": article.pk})


def test_the_button_needs_a_known_action(article, editor, client_for):
    response = client_for(editor).post(watch_url(article), {"action": "follow"})

    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert not services.is_watching(editor, article)


def test_the_button_needs_login(article, client):
    watches = ArticleWatch.objects.count()

    response = client.post(watch_url(article), {"action": "watch"})

    assert response.status_code == HTTPStatus.FOUND
    assert ArticleWatch.objects.count() == watches


def test_an_article_you_cannot_read_cannot_be_watched(article, create_user, client_for):
    outsider = create_user()
    article.other_read = False
    article.save()

    response = client_for(outsider).post(watch_url(article), {"action": "watch"})

    assert response.status_code == HTTPStatus.FORBIDDEN
    assert not services.is_watching(outsider, article)


def test_the_button_only_posts(article, editor, client_for):
    response = client_for(editor).get(watch_url(article))

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


# Second review.


def test_a_moderator_sees_notifications_about_restricted_articles(
    article, editor, create_user, on_commit
):
    moderator = create_user(username="moderator")
    moderator.user_permissions.add(
        Permission.objects.get(
            content_type=ContentType.objects.get_for_model(Article), codename="moderate"
        )
    )
    moderator = type(moderator).objects.get(pk=moderator.pk)  # Fresh permission cache.
    services.watch(moderator, article)
    article.other_read = False
    article.save()

    add_revision(article, editor)

    assert Article.objects.can_read(moderator).filter(pk=article.pk).exists()
    assert visible(moderator).count() == 1


def test_switching_back_to_an_older_revision_is_told(
    article, author, editor, client_for, on_commit
):
    first = article.current_revision
    add_revision(article, author)
    Notification.objects.all().delete()

    client_for(editor).post(
        reverse(
            "wiki:change_revision",
            kwargs={"article_id": article.pk, "revision_id": first.pk},
        )
    )

    article.refresh_from_db()
    assert article.current_revision == first
    notification = only_notification(author)
    assert notification.actor == editor
    assert notification.data["action"] == Action.EDITED


def test_switching_to_a_deleted_revision_is_told_as_a_deletion(
    article, author, editor, client_for, on_commit
):
    article.owner = author
    article.save()
    deleted = add_revision(article, editor, deleted=True)
    add_revision(article, editor, deleted=False)
    Notification.objects.all().delete()

    client_for(editor).post(
        reverse(
            "wiki:change_revision",
            kwargs={"article_id": article.pk, "revision_id": deleted.pk},
        )
    )

    assert only_notification(author).data["action"] == Action.DELETED


def test_switching_a_file_to_another_revision_is_told(
    article, author, editor, client_for, on_commit
):
    attachment = attach(article, editor)
    original = attachment.current_revision
    replace_file(attachment, editor)
    Notification.objects.all().delete()

    client_for(editor).post(
        reverse(
            "wiki:attachments_revision_change",
            kwargs={
                "article_id": article.pk,
                "attachment_id": attachment.pk,
                "revision_id": original.pk,
            },
        )
    )

    attachment.refresh_from_db()
    assert attachment.current_revision == original
    assert message(only_notification(author)) == "editor replaced notes.txt on Editing Guide."


def test_a_failure_before_telling_watchers_does_not_stop_the_change(
    article, author, editor, on_commit, monkeypatch, caplog
):
    def fail():
        raise RuntimeError("database down")

    monkeypatch.setattr(handlers, "get_user_model", fail)

    revision = add_revision(article, editor)

    article.refresh_from_db()
    assert article.current_revision == revision
    assert "Telling the watchers of article" in caplog.text


def test_a_change_after_it_is_read_is_a_new_notification(
    article, author, editor, create_user, on_commit, monkeypatch
):
    add_revision(article, editor)
    first = only_notification(author)
    first_of_queryset = QuerySet.first

    def read_just_after_lookup(queryset):
        # The watcher opens the article between the lookup and the update.
        found = first_of_queryset(queryset)
        if isinstance(found, Notification) and found.pk == first.pk:
            Notification.objects.filter(pk=first.pk).update(read_at=timezone.now())
        return found

    monkeypatch.setattr(QuerySet, "first", read_just_after_lookup)

    add_revision(article, create_user(username="other"))

    first.refresh_from_db()
    assert first.is_read
    assert first.data["count"] == 1
    [new] = unread(author)
    assert new.pk != first.pk
    assert new.data["count"] == 1


# Third review.


def test_hidden_while_a_page_above_it_is_deleted(root, author, editor, create_user, on_commit):
    section = URLPath.create_urlpath(root, "section", title="Section", content="x")
    page = URLPath.create_urlpath(section, "page", title="Page", content="x").article
    watcher = create_user(username="watcher")
    services.watch(watcher, page)
    add_revision(page, editor)
    assert visible(watcher).count() == 1

    # Deleting the section hides the page (the wiki shows the section's deleted page).
    add_revision(section.article, author, deleted=True)
    assert not visible(watcher).exists()
    assert not unread(watcher).exists()

    # Restoring it shows the notification again, still unread.
    add_revision(section.article, author, deleted=False)
    assert unread(watcher).count() == 1


def test_a_file_cannot_be_switched_to_another_files_revision(
    article, author, editor, client_for, on_commit
):
    notes = attach(article, editor, name="notes.txt")
    other = attach(article, editor, name="other.txt")
    Notification.objects.all().delete()

    response = client_for(editor).post(
        reverse(
            "wiki:attachments_revision_change",
            kwargs={
                "article_id": article.pk,
                "attachment_id": notes.pk,
                "revision_id": other.current_revision.pk,
            },
        )
    )

    assert response.status_code == HTTPStatus.NOT_FOUND
    notes.refresh_from_db()
    assert notes.current_revision.attachment_id == notes.pk
    assert not told(author)
