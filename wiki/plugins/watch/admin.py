from django.contrib import admin

from wiki.plugins.watch.models import ArticleWatch


@admin.register(ArticleWatch)
class ArticleWatchAdmin(admin.ModelAdmin):
    list_display = ("user", "article", "created_on")
    list_select_related = ("user", "article__current_revision")
    search_fields = ("user__username", "article__current_revision__title")
    raw_id_fields = ("user", "article")
