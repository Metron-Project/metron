# Metron API Documentation

Welcome to the Metron API documentation. This API provides programmatic access to comic book metadata including series, issues, characters, creators, and more.

## Table of Contents

- [Overview](#overview)
- [Getting Started](#getting-started)
- [Authentication](#authentication)
- [Base URL](#base-url)
- [Common Patterns](#common-patterns)
- [Endpoints](#endpoints)
    - [Arc](#arc)
    - [Character](#character)
    - [Creator](#creator)
    - [Issue](#issue)
    - [Publisher](#publisher)
    - [Imprint](#imprint)
    - [Series](#series)
    - [Team](#team)
    - [Universe](#universe)
    - [Collection](#collection)
    - [Pull List](#pull-list)
    - [Wish List](#wish-list)
    - [Reading List](#reading-list)
    - [Supporting Resources](#supporting-resources)
- [Filtering](#filtering)
- [Pagination](#pagination)
- [Error Handling](#error-handling)
- [Conditional Requests](#conditional-requests)
- [Rate Limiting](#rate-limiting)
- [Additional Resources](#additional-resources)

## Overview

The Metron API is a RESTful API that provides access to a comprehensive database of comic book information. The API supports read operations for all authenticated users and write operations for users in the editor group or administrators.

**Key Features:**

- Comprehensive comic book metadata
- Read and write operations
- Advanced filtering and search
- Paginated responses
- External ID mapping (Comic Vine, Grand Comics Database)
- Image uploads for editor and admin users
- Perceptual hash matching for covers
- Conditional requests with `If-Modified-Since` / `Last-Modified` headers

**Version:** v1.0

## Getting Started

### Quick Start

1. **Explore the API:** Browse available endpoints at `/docs/` (Swagger UI)
2. **Get API Schema:** Download the OpenAPI schema at `/api/schema/`
3. **Authenticate:** Obtain credentials or use session authentication
4. **Make Requests:** Start querying the API endpoints

### Example Request

```bash
# Get a list of issues
curl -X GET https://metron.cloud/api/issue/ \
  -u "username:password"
```

## Authentication

All API endpoints require authentication.

### Authentication Methods

#### 1. Basic Authentication

- Use your username and password
- Include in request header: `Authorization: Basic <base64-encoded-credentials>`
- Or use `-u username:password` with curl
- Suitable for programmatic access

#### 2. Token Authentication** (recommended for scripts and third-party apps)

- Generate a token from your account page's **API Tokens** section (never share it, and never commit it to source control)
- Include in request header: `Authorization: Bearer <token>`
- You can create multiple tokens (e.g. one per application) and revoke any of them individually without changing your password
- Tokens don't expire by default

```bash
# Get a list of issues using a token
curl -X GET https://metron.cloud/api/issue/ \
  -H "Authorization: Bearer <your-token>"
```

### Permissions

- **Authenticated Users:** Full read access to all data
- **Editor Group Members:** Read access plus ability to create and modify content
- **Admin Users:** Full administrative capabilities including all editor permissions

## Base URL

```bash
https://metron.cloud/api/
```

All endpoints are relative to this base URL.

## Common Patterns

### List and Retrieve

Most resources follow a standard pattern:

- **List:** `GET /api/{resource}/` - Get paginated list
- **Retrieve:** `GET /api/{resource}/{id}/` - Get single item
- **Create:** `POST /api/{resource}/` - Create new item (requires editor or admin)
- **Update:** `PUT/PATCH /api/{resource}/{id}/` - Update item (requires editor or admin)

### Attribution

Detail responses for arcs, characters, creators, imprints, issues, publishers, series, teams, and
universes include a read-only `attribution` list naming where descriptive content (such as `desc`)
was adapted from. If you reuse that content, credit these sources, since some licenses require it
(Wikipedia's CC BY-SA, for example). List responses don't include it.

```json
"attribution": [
  {"source": "Wikipedia", "url": "https://en.wikipedia.org/wiki/Spider-Man"},
  {"source": "Marvel", "url": "https://www.marvel.com/characters/spider-man-peter-parker"}
]
```

### Nested Resources

Some resources include nested actions:

- **Issue List:** `GET /api/arc/{id}/issue_list/` - Get issues for a story arc
- **Series List:** `GET /api/publisher/{id}/series_list/` - Get series for a publisher

### Common Query Parameters

- `?page=N` - Pagination
- `?name=search` - Name-based filtering
- `?modified_gt=2025-01-01T00:00:00Z` - Modified after date
- `?cv_id=12345` - Filter by Comic Vine ID
- `?gcd_id=67890` - Filter by Grand Comics Database ID

---

## Endpoints

### Arc

Story arcs that span multiple issues, often across different series.

**Base Path:** `/api/arc/`

**Actions:**

- `GET /api/arc/` - List all arcs
- `GET /api/arc/{id}/` - Retrieve arc details
- `POST /api/arc/` - Create new arc (requires editor or admin)
- `PUT/PATCH /api/arc/{id}/` - Update arc (requires editor or admin)
- `GET /api/arc/{id}/issue_list/` - List issues in this arc

**Filters:**

- `name` - Arc name (case-insensitive, partial match)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Secret Wars",
  "slug": "secret-wars",
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `desc` - Description
    - `image` - Cover image URL
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Get all arcs with "secret" in the name
GET /api/arc/?name=secret

# Get issues in an arc
GET /api/arc/123/issue_list/
```

---

### Character

Comic book characters appearing in issues.

**Base Path:** `/api/character/`

**Actions:**

- `GET /api/character/` - List all characters
- `GET /api/character/{id}/` - Retrieve character details
- `POST /api/character/` - Create new character (requires editor or admin)
- `PUT/PATCH /api/character/{id}/` - Update character (requires editor or admin)
- `GET /api/character/{id}/issue_list/` - List issues featuring this character

**Filters:**

- `name` - Character name (case-insensitive, partial match)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Spider-Man",
  "slug": "spider-man",
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `alias` - Character aliases
    - `desc` - Description
    - `image` - Character image URL
    - `creators` - Array of creator objects
    - `teams` - Array of team objects
    - `universes` - Array of universe objects
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Find Spider-Man
GET /api/character/?name=spider-man

# Get all issues featuring a character
GET /api/character/456/issue_list/
```

---

### Creator

Writers, artists, and other comic book creators.

**Base Path:** `/api/creator/`

**Actions:**

- `GET /api/creator/` - List all creators
- `GET /api/creator/{id}/` - Retrieve creator details
- `POST /api/creator/` - Create new creator (requires editor or admin)
- `PUT/PATCH /api/creator/{id}/` - Update creator (requires editor or admin)

**Filters:**

- `name` - Creator name (case-insensitive, partial match)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Stan Lee",
  "slug": "stan-lee",
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `desc` - Biography
    - `birth` - Birth date
    - `death` - Death date
    - `image` - Creator photo URL
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Find creators by name
GET /api/creator/?name=lee

# Get creator details
GET /api/creator/789/
```

---

### Issue

Individual comic book issues.

**Base Path:** `/api/issue/`

**Actions:**

- `GET /api/issue/` - List all issues
- `GET /api/issue/{id}/` - Retrieve issue details
- `POST /api/issue/` - Create new issue (requires editor or admin)
- `PUT/PATCH /api/issue/{id}/` - Update issue (requires editor or admin)

**Extensive Filtering:**

The Issue endpoint supports the most comprehensive filtering options:

**Date Filters:**

- `store_date` - Store date (exact match, YYYY-MM-DD)
- `store_date_range_after` - Store date on or after
- `store_date_range_before` - Store date on or before
- `foc_date` - Final order cutoff date (exact match)
- `foc_date_range_after` - FOC date on or after
- `foc_date_range_before` - FOC date on or before
- `cover_date_range_after` - Cover date on or after
- `cover_date_range_before` - Cover date on or before
- `cover_year` - Cover date year
- `cover_month` - Cover date month (1-12)

**Series Filters:**

- `series_name` - Series name (searches all words, case-insensitive)
- `series_alt_names` - Series alternative name (partial match)
- `series_q` - Quick search across both series name and alternative names (searches all words, case-insensitive)
- `series_id` - Series Metron ID
- `series_volume` - Series volume number
- `series_year_began` - Series start year

**Publisher/Imprint Filters:**

- `publisher_name` - Publisher name (partial match)
- `publisher_id` - Publisher Metron ID
- `imprint_name` - Imprint name (partial match)
- `imprint_id` - Imprint Metron ID

**Issue Identification:**

- `number` - Issue number (case-insensitive, exact match)
- `alt_number` - Alternate number (case-insensitive, exact match)
- `sku` - Distributor SKU (case-insensitive exact match against the main cover or any variant cover).
- `upc` - UPC code (exact match against the main cover or any variant cover).
- `upc_starts_with` - UPC code prefix match. Useful for mobile barcode scanners (e.g. Google ML Kit, AVFoundation) that only read the 12-digit UPC-A and drop the 5-digit EAN supplemental — pass just those 12 digits to match issues whose stored `upc` begins with them.
- `cv_id` - Comic Vine ID
- `gcd_id` - Grand Comics Database ID
- `missing_cv_id` - Boolean, issues without Comic Vine ID
- `missing_gcd_id` - Boolean, issues without GCD ID
- `cover_hash` - Perceptual hash for cover matching
- `cover_hash_near` - Perceptual hash near match: returns issues whose main cover hash is within `cover_hash_max_distance` bits of the supplied 16-character hex hash, sorted closest first
- `cover_hash_max_distance` - Maximum Hamming distance (0-20, default 10) for `cover_hash_near`. Has no effect without `cover_hash_near`, but out-of-range values are still rejected with a 400

The `sku` and `upc` filters match main and variant covers and return each matching parent issue once,
even when multiple covers match. Variant matching applies only to `upc` and `sku`, not `upc_starts_with`.
The list response keeps the issue's main cover; retrieve the issue detail to inspect its
`variants` and identify the cover with the matching SKU or UPC. Other supplied filters still apply.
The website's issue search also supports exact SKU and UPC matches against main and variant covers.
SKU searches require the complete value; they do not match prefixes or substrings.

**Content Filters:**

- `rating` - Content rating (exact match)
- `desc_is_solicitation` - Boolean, issues whose description is (or isn't) the publisher's solicitation text

**Creator/Role Filters:**

- `creator_id` - Creator Metron ID (exact match, filters issues with a credit for this creator)
- `role_id` - Role Metron ID (filters issues where a creator has this role; accepts a single ID or multiple comma-separated IDs, e.g. `?role_id=1,2`)

**Character/Team/Universe Filters:**

- `character_id` - Character Metron ID (exact match)
- `team_id` - Team Metron ID (exact match)
- `universe_id` - Universe Metron ID (exact match)

**Metadata:**

- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 50,
  "series": {
    "id": 15,
    "name": "Asgardians of the Galaxy",
    "volume": 1,
    "year_began": 2018
  },
  "number": "1",
  "issue": "Asgardians of the Galaxy (2018) #1",
  "cover_date": "2018-11-01",
  "store_date": "2018-09-05",
  "image": "https://static.metron.cloud/media/issue/2018/11/15/6594966-01.jpg",
  "cover_hash": "c585eb18bf1e5423",
  "modified": "2024-12-28T13:27:10.206628-05:00"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `desc` - Issue description
    - `desc_is_solicitation` - Boolean, `true` when `desc` is the publisher's solicitation text rather than a description written by a Metron editor. Editors can set it on POST/PUT/PATCH, and it defaults to `false`. A PUT or PATCH that changes `desc` without sending `desc_is_solicitation` resets it to `false`; send `desc_is_solicitation` with the new `desc` to set it explicitly. Differences only in line endings or leading/trailing whitespace don't count as a change. An issue with an empty `desc` is always stored with `desc_is_solicitation` set to `false`.
    - `series` - Expanded compared to the list view, adding `sort_name`, `series_type` (object with `id`/`name`), `genres` (array of genre objects), `alt_names` (array of alternate series names), and `language` (ISO 639-1 code, e.g. `"en"`, `"it"`)
    - `price` - Cover price amount as a decimal string (e.g. `"3.99"`). See `price_currency` for the currency.
    - `price_currency` - ISO 4217 currency code for the cover price (e.g. `"USD"`, `"GBP"`).
    - `sku` - Distributor SKU
    - `isbn` - ISBN number
    - `upc` - UPC code
    - `page_count` - Number of pages
    - `rating` - Content rating object
    - `average_rating` - Average community star rating (1.0 to 5.0, null if no ratings). Not included in the list endpoint.
    - `rating_count` - Total number of community star ratings. Not included in the list endpoint.
    - `arcs` - Story arcs
    - `characters` - Characters appearing
    - `teams` - Teams appearing
    - `universes` - Universes
    - `credits` - Creator credits with roles
    - `variants` - Variant covers
    - `reprints` - Reprinted issues
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `cover_hash` - Perceptual image hash
    - `foc_date` - Final order cutoff date
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Cover Price (Write):**

The `price` field accepts two formats on POST/PATCH:

- **Decimal string** — defaults to USD: `"3.99"`
- **Object** — for non-USD prices: `{"amount": 3.99, "currency": "GBP"}`

Supported currencies: `USD`, `GBP`, `EUR`, `ITL`. Unsupported currency codes will return a `400 Bad Request`.

**Cover Hash:**
The `cover_hash` field contains a perceptual hash generated using [ImageHash](https://github.com/JohannesBuchner/imagehash). This allows for finding similar or duplicate covers.

To identify an issue from a cover scan or photo, compute its hash with `imagehash.phash()` using the
default settings (an 8×8, 64-bit hash, sent as its 16-character hex string) and pass it to
`cover_hash_near`. Two images of the same cover rarely hash identically, so `cover_hash_near` matches
by Hamming distance, the number of differing bits, instead of requiring equality. Results are sorted
closest first.

The default distance of 10 suits covers taken from digital comic files, which are usually within a
few bits of the correct issue. Some digital editions use different trade dress from the print cover
stored on Metron (for example, no price or UPC barcode box), which can put the correct issue 12-18
bits away. Camera scans of the correct cover commonly differ by up to 16 bits. If a search at the
default returns nothing, retry with a larger `cover_hash_max_distance` (up to 20) and treat the
results as candidates rather than a confirmed match: wider searches return more unrelated covers.

Some digital comics use a wraparound, double-page spread as the cover: the back cover on the left
half and the front cover on the right. Metron stores only the front cover, so hashing the whole
spread won't match. When the cover is clearly landscape (width/height above about 1.2; single covers
are about 0.65 and spreads about 1.3), split it exactly at the midpoint and search with the hash of
each half: usually the right half, or the left half for right-to-left books such as manga. Don't
adjust the cut for spines or margins, since moving it even a pixel can change the hash by a few bits.
[Metron-Tagger](https://github.com/Metron-Project/metron-tagger) does this when matching covers.

Unrelated covers can be as close as 8 bits, and collected editions (trade paperbacks, hardcovers)
often reuse an issue's cover exactly, so a distance alone doesn't confirm a match. Check the top few
results against the scanned cover. Only main covers are searched, not variants. Issues without a
cover hash are never returned, and an invalid hash or distance returns `400 Bad Request`.

```python
import imagehash
from PIL import Image

cover_hash = str(imagehash.phash(Image.open("cover.jpg")))  # e.g. "c585eb18bf1e5423"

# Wraparound spread: also hash each half, split exactly at the midpoint
img = Image.open("cover.jpg")
width, height = img.size
if width / height > 1.2:
    mid = width // 2
    front_hash = str(imagehash.phash(img.crop((mid, 0, width, height))))  # right half
    back_hash = str(imagehash.phash(img.crop((0, 0, mid, height))))  # left half (manga front)
```

```bash
# Find issues whose cover is within the default distance (10 bits)
GET /api/issue/?cover_hash_near=c585eb18bf1e5423

# Nothing found? Retry with a wider distance and check the candidates
GET /api/issue/?cover_hash_near=c585eb18bf1e5423&cover_hash_max_distance=16
```

**Examples:**

```bash
# Get issues from January 2025
GET /api/issue/?store_date_range_after=2025-01-01&store_date_range_before=2025-01-31

# Get issues with a cover date in January 2025
GET /api/issue/?cover_date_range_after=2025-01-01&cover_date_range_before=2025-01-31

# Find issues by series name
GET /api/issue/?series_name=amazing spider-man

# Get issues from a specific publisher
GET /api/issue/?publisher_name=marvel

# Find issues without Comic Vine IDs
GET /api/issue/?missing_cv_id=true

# Find issues whose description is the publisher's solicitation text
GET /api/issue/?desc_is_solicitation=true

# Search by cover year and month
GET /api/issue/?cover_year=2024&cover_month=12

# Find by UPC
GET /api/issue/?upc=75960609558200111

# Find by the 12-digit UPC-A from a mobile barcode scanner (no EAN supplemental)
GET /api/issue/?upc_starts_with=759606095582

# Find issues whose cover looks like a scanned cover (closest first)
GET /api/issue/?cover_hash_near=c585eb18bf1e5423

# Same, but stricter, and limited to one series
GET /api/issue/?cover_hash_near=c585eb18bf1e5423&cover_hash_max_distance=6&series_id=123

# Get all issues with a credit for a specific creator
GET /api/issue/?creator_id=123

# Get all issues where a creator has a specific role
GET /api/issue/?role_id=1

# Get all issues where a creator has any of several roles (comma-separated)
GET /api/issue/?role_id=1,2

# Get all issues featuring a specific character
GET /api/issue/?character_id=456

# Get all issues featuring a specific team
GET /api/issue/?team_id=789

# Get all issues set in a specific universe
GET /api/issue/?universe_id=10
```

---

### Publisher

Comic book publishers.

**Base Path:** `/api/publisher/`

**Actions:**

- `GET /api/publisher/` - List all publishers
- `GET /api/publisher/{id}/` - Retrieve publisher details
- `POST /api/publisher/` - Create new publisher (requires editor or admin)
- `PUT/PATCH /api/publisher/{id}/` - Update publisher (requires editor or admin)
- `GET /api/publisher/{id}/series_list/` - List series from this publisher

**Filters:**

- `name` - Publisher name (case-insensitive, partial match)
- `alt_names` - Publisher alternative name (partial match)
- `q` - Quick search across both `name` and `alt_names` (searches all words, case-insensitive)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Marvel Comics",
  "slug": "marvel-comics",
  "founded": 1939,
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `alt_names` - Array of alternative publisher names
    - `country` - ISO 3166-1 alpha-2 country code (e.g. `"US"`, `"GB"`)
    - `desc` - Description
    - `image` - Publisher logo URL
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Country (Write):**

The `country` field on POST/PATCH accepts any ISO 3166-1 alpha-2 code recognized by `django-countries`; the API does not restrict which countries are accepted. The website's publisher form is more restrictive — it currently only allows `"US"`, `"GB"`, and `"IT"` — but that restriction applies to the web UI only, not the API.

**Example:**

```bash
# Get all publishers
GET /api/publisher/

# Quick search by name or alternative name
GET /api/publisher/?q=house of ideas

# Search for a publisher by alternative name only
GET /api/publisher/?alt_names=house of ideas

# Get series from a publisher
GET /api/publisher/1/series_list/
```

---

### Imprint

Publisher imprints (e.g., Vertigo, MAX).

**Base Path:** `/api/imprint/`

**Actions:**

- `GET /api/imprint/` - List all imprints
- `GET /api/imprint/{id}/` - Retrieve imprint details
- `POST /api/imprint/` - Create new imprint (requires editor or admin)
- `PUT/PATCH /api/imprint/{id}/` - Update imprint (requires editor or admin)

**Filters:**

- `name` - Imprint name (case-insensitive, partial match)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Vertigo",
  "slug": "vertigo",
  "founded": 1993,
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `publisher` - Parent publisher object
    - `desc` - Description
    - `image` - Imprint logo URL
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Find imprints
GET /api/imprint/?name=vertigo
```

---

### Series

Comic book series.

**Base Path:** `/api/series/`

**Actions:**

- `GET /api/series/` - List all series
- `GET /api/series/{id}/` - Retrieve series details
- `POST /api/series/` - Create new series (requires editor or admin)
- `PUT/PATCH /api/series/{id}/` - Update series (requires editor or admin)
- `GET /api/series/{id}/issue_list/` - List issues in this series

**Extensive Filtering:**

**Basic Filters:**

- `name` - Series name (searches all words, case-insensitive)
- `alt_names` - Alternative series name (partial match)
- `q` - Quick search across both `name` and `alt_names` (searches all words, case-insensitive)
- `language` - Series language (exact match, ISO 639-1 code, e.g. `en`, `it`)
- `volume` - Volume number
- `year_began` - Year series started
- `year_end` - Year series ended

**Publisher/Imprint:**

- `publisher_id` - Publisher Metron ID
- `publisher_name` - Publisher name (partial match)
- `imprint_id` - Imprint Metron ID
- `imprint_name` - Imprint name (partial match)

**Series Type:**

- `series_type_id` - Series type Metron ID
- `series_type` - Series type name (partial match)

**Status:**

- `status` - Series status (choices: continuing, completed, cancelled, hiatus)

**External IDs:**

- `cv_id` - Comic Vine ID
- `missing_cv_id` - Boolean, series without Comic Vine ID
- `gcd_id` - Grand Comics Database ID
- `missing_gcd_id` - Boolean, series without GCD ID

**Creator/Role/Character/Team/Universe Filters:**

- `creator_id` - Creator Metron ID (exact match, filters series containing at least one issue with a credit for this creator)
- `role_id` - Role Metron ID (filters series where a creator has this role; accepts a single ID or multiple comma-separated IDs, e.g. `?role_id=1,2`)
- `character_id` - Character Metron ID (exact match, filters series containing at least one issue featuring this character)
- `team_id` - Team Metron ID (exact match, filters series containing at least one issue featuring this team)
- `universe_id` - Universe Metron ID (exact match, filters series containing at least one issue set in this universe)

**Metadata:**

- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "series": "Amazing Spider-Man (1963)",
  "year_began": 1963,
  "year_end": null,
  "volume": 1,
  "issue_count": 900,
  "publisher": {
    "id": 1,
    "name": "Marvel"
  },
  "series_type": {
    "id": 1,
    "name": "Single Issue"
  },
  "cv_id": 18693,
  "gcd_id": 621,
  "modified": "2025-01-15T10:30:00Z"
}
```

- `publisher` - Object with `id`/`name` for the series' publisher
- `series_type` - Object with `id`/`name` (e.g. Single Issue, Trade Paperback, Hardcover)

**Detail Response Fields:**

- All list fields plus:
    - `imprint` - Imprint object (if applicable)
    - `status` - Series status (continuing, completed, cancelled, hiatus)
    - `alt_names` - Array of alternative series names
    - `language` - ISO 639-1 language code (e.g. `"en"`, `"it"`)
    - `desc` - Description
    - `genres` - Array of genre objects
    - `associated` - Associated series
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Series Status Choices:**

- `continuing` - Ongoing series
- `completed` - Finished series
- `cancelled` - Cancelled series
- `hiatus` - On hiatus

**Language (Write):**

The `language` field on POST/PATCH accepts any language code from Django's built-in language list (~100 languages, e.g. `"en"`, `"it"`, `"fr"`, `"ja"`) and defaults to `"en"` if omitted. The website's series form is more restrictive — it currently only allows `"en"` and `"it"` — but that restriction applies to the web UI only, not the API.

**Examples:**

```bash
# Search for series by name (all words must match)
GET /api/series/?name=amazing spider-man

# Quick search by name or alternative name
GET /api/series/?q=betty veronica

# Search for series by alternative name only
GET /api/series/?alt_names=veronica spectacular

# Get Italian-language series
GET /api/series/?language=it

# Get Marvel ongoing series
GET /api/series/?publisher_name=marvel&status=continuing

# Find series by type
GET /api/series/?series_type=mini-series

# Get series from a specific year
GET /api/series/?year_began=2020

# Get issues in a series
GET /api/series/123/issue_list/

# Get all series with at least one issue credited to a specific creator
GET /api/series/?creator_id=123

# Get all series filtered by imprint
GET /api/series/?imprint_id=5

# Get all series featuring a specific character
GET /api/series/?character_id=456

# Get all series featuring a specific team
GET /api/series/?team_id=789

# Get all series set in a specific universe
GET /api/series/?universe_id=10

# Get all series where a creator has a specific role
GET /api/series/?role_id=1

# Get all series where a creator has any of several roles (comma-separated)
GET /api/series/?role_id=1,2
```

---

### Team

Superhero teams and groups.

**Base Path:** `/api/team/`

**Actions:**

- `GET /api/team/` - List all teams
- `GET /api/team/{id}/` - Retrieve team details
- `POST /api/team/` - Create new team (requires editor or admin)
- `PUT/PATCH /api/team/{id}/` - Update team (requires editor or admin)
- `GET /api/team/{id}/issue_list/` - List issues featuring this team

**Filters:**

- `name` - Team name (case-insensitive, partial match)
- `cv_id` - Comic Vine ID (exact match)
- `gcd_id` - Grand Comics Database ID (exact match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Avengers",
  "slug": "avengers",
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `desc` - Description
    - `image` - Team image URL
    - `creators` - Array of creator objects
    - `universes` - Array of universe objects
    - `cv_id` - Comic Vine ID
    - `gcd_id` - Grand Comics Database ID
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Find teams
GET /api/team/?name=avengers

# Get issues featuring a team
GET /api/team/789/issue_list/
```

---

### Universe

Comic book universes (e.g., Earth-616, Earth-1).

**Base Path:** `/api/universe/`

**Actions:**

- `GET /api/universe/` - List all universes
- `GET /api/universe/{id}/` - Retrieve universe details
- `POST /api/universe/` - Create new universe (requires editor or admin)
- `PUT/PATCH /api/universe/{id}/` - Update universe (requires editor or admin)

**Filters:**

- `name` - Universe name (case-insensitive, partial match)
- `designation` - Universe designation (case-insensitive, partial match)
- `modified_gt` - Modified after datetime

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Earth-616",
  "slug": "earth-616",
  "designation": "616",
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `publisher` - Publisher object
    - `desc` - Description
    - `image` - Universe image URL
    - `resource_url` - Link to web UI
    - `attribution` - Sources the descriptive content was adapted from, as a list of `{"source", "url"}` objects (empty if none). `source` is one of `Wikipedia`, `Marvel`, `DC`, or `Grand Comics Database`

**Example:**

```bash
# Find universes by designation
GET /api/universe/?designation=616
```

---

### Collection

User comic book collections with tracking for ownership, grading, reading status, multiple read dates, and personal ratings.

**Base Path:** `/api/collection/`

**Actions:**

- `GET /api/collection/` - List authenticated user's collection items
- `GET /api/collection/{id}/` - Retrieve collection item details (must belong to user)
- `PATCH /api/collection/{id}/` - Update a collection item's rating (must belong to user)
- `PUT /api/collection/{id}/` - Update a collection item's rating (must belong to user)
- `DELETE /api/collection/{id}/` - Remove a collection item (must belong to user)
- `POST /api/collection/add/` - Add an issue to the collection
- `GET /api/collection/stats/` - Get collection statistics
- `GET /api/collection/missing_series/` - Get series where user has incomplete runs
- `GET /api/collection/missing_issues/{series_id}/` - Get specific missing issues for a series
- `POST /api/collection/scrobble/` - Quick scrobble: mark an issue as read

**Collection Management:**

The API provides read access, endpoints for adding and removing items, a rating-only update endpoint, and the scrobble endpoint for marking issues as read.

**Authentication:**

- **Required:** All collection endpoints require authentication
- **Access:** Users can only view their own collection items
- Attempting to access another user's collection item returns `404 Not Found`

**Extensive Filtering:**

The Collection endpoint supports comprehensive filtering for organizing and searching your collection:

**Series Filters:**

- `series_name` - Series name (searches all words, case-insensitive)
- `series_type` - Series type ID
- `issue__series` - Series Metron ID (exact match)
- `issue_number` - Issue number (case-insensitive, exact match)

**Publisher/Imprint Filters:**

- `publisher_name` - Publisher name (partial match)
- `publisher_id` - Publisher Metron ID
- `imprint_name` - Imprint name (partial match)
- `imprint_id` - Imprint Metron ID

**Collection Metadata:**

- `book_format` - Format type (choices: PRINT, DIGITAL, BOTH)
- `storage_location` - Storage location (partial match)
- `purchase_store` - Purchase store (partial match)

**Purchase Date Filters:**

- `purchase_date` - Purchase date (exact match, YYYY-MM-DD)
- `purchase_date_gt` - Purchased after date
- `purchase_date_lt` - Purchased before date
- `purchase_date_gte` - Purchased on or after date
- `purchase_date_lte` - Purchased on or before date

**Reading Status:**

- `is_read` - Boolean, filter by read status
- `date_read` - Date read (exact match, YYYY-MM-DD)
- `date_read_gt` - Read after date
- `date_read_lt` - Read before date
- `date_read_gte` - Read on or after date
- `date_read_lte` - Read on or before date

**Grading:**

- `grade` - Comic book grade (CGC scale: 0.5 to 10.0)
- `grading_company` - Grading company (choices: CGC, CBCS, PGX)

**Rating:**

- `rating` - Personal rating (1-5 stars)

**Metadata:**

- `modified_gt` - Modified after datetime

**List Response Fields:**
```json
{
  "id": 1,
  "user": {
    "id": 5,
    "username": "johndoe"
  },
  "issue": {
    "id": 5432,
    "series": {
      "id": 789,
      "name": "Amazing Spider-Man",
      "volume": 1,
      "series_type": {
        "id": 1,
        "name": "Ongoing Series"
      }
    },
    "number": "1",
    "cover_date": "2024-03-01",
    "store_date": "2024-01-10",
    "modified": "2025-01-10T14:20:00Z"
  },
  "quantity": 1,
  "book_format": "Print",
  "grade": "9.6",
  "grading_company": "CGC (Certified Guaranty Company)",
  "purchase_date": "2024-01-15",
  "is_read": true,
  "read_dates": [
    {
      "id": 1,
      "read_date": "2024-03-20T19:30:00Z",
      "created_on": "2024-03-20T19:35:00Z"
    },
    {
      "id": 2,
      "read_date": "2024-01-15T14:00:00Z",
      "created_on": "2024-01-15T14:05:00Z"
    }
  ],
  "read_count": 2,
  "rating": 5,
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `date_read` - Most recent read date/time (auto-synced from read_dates)
    - `purchase_price` - Purchase price
    - `purchase_store` - Store where purchased
    - `storage_location` - Where the item is stored
    - `notes` - Personal notes
    - `resource_url` - Link to web UI
    - `created_on` - When item was added to collection

**Read Dates Fields:**

- `is_read` - Boolean indicating if the item has been read (auto-synced from read_dates)
- `date_read` - Most recent read date/time (auto-synced from read_dates, detail view only)
- `read_dates` - Array of read date objects in descending order (most recent first). Each object contains:
    - `id` - Read date entry ID
    - `read_date` - Date/time the issue was read
    - `created_on` - When the read date entry was created
- `read_count` - Total number of times read (count of read_dates array)

**Stats Response Fields:**
```json
{
  "total_items": 1234,
  "total_quantity": 1350,
  "total_value": "45678.50",
  "read_count": 890,
  "unread_count": 344,
  "by_format": [
    {
      "book_format": "PRINT",
      "count": 1100
    },
    {
      "book_format": "DIGITAL",
      "count": 134
    }
  ]
}
```

**Book Format Choices:**

- `PRINT` - Physical/Print edition
- `DIGITAL` - Digital edition
- `BOTH` - Both print and digital

**Grading Company Choices:**

- `CGC` - CGC (Certified Guaranty Company)
- `CBCS` - CBCS (Comic Book Certification Service)
- `PGX` - PGX (Professional Grading Experts)

**Grade Scale:**

Uses the standard 10-point CGC grading scale:

- `10.0` - Gem Mint
- `9.9` - Mint
- `9.8` - NM/M (Near Mint/Mint)
- `9.6` - NM+ (Near Mint+)
- `9.4` - NM (Near Mint)
- `9.2` - NM- (Near Mint-)
- `9.0` - VF/NM (Very Fine/Near Mint)
- `8.5` - VF+ (Very Fine+)
- `8.0` - VF (Very Fine)
- `7.5` - VF- (Very Fine-)
- `7.0` - FN/VF (Fine/Very Fine)
- `6.5` - FN+ (Fine+)
- `6.0` - FN (Fine)
- `5.5` - FN- (Fine-)
- `5.0` - VG/FN (Very Good/Fine)
- And continues down to `0.5` (Poor)

**Examples:**
```bash
# Get your entire collection
GET /api/collection/

# Get collection statistics
GET /api/collection/stats/

# Find unread issues
GET /api/collection/?is_read=false

# Find graded comics
GET /api/collection/?grading_company=CGC

# Find comics rated 5 stars
GET /api/collection/?rating=5

# Find issues from a specific series
GET /api/collection/?series_name=amazing spider-man

# Find print comics in storage
GET /api/collection/?book_format=PRINT&storage_location=longbox

# Find comics purchased in a date range
GET /api/collection/?purchase_date_gte=2024-01-01&purchase_date_lte=2024-12-31

# Find high-grade comics (9.6 and above)
GET /api/collection/?grade=9.6

# Combine multiple filters
GET /api/collection/?series_name=spider-man&is_read=true&rating=5

# Get details of a specific collection item
GET /api/collection/123/
```

---

#### Add Item Endpoint

Adds an issue to your collection without affecting read status. To add and mark as read in one call, use the [scrobble endpoint](#scrobble-endpoint) instead.

**Endpoint:** `POST /api/collection/add/`

**Purpose:**

- Add an issue to your collection with optional quantity, format, grading, purchase, and storage details
- Idempotent: adding an issue already in your collection returns the existing item unchanged (no fields are updated)

**Request Body:**

```json
{
  "issue_id": 12345,
  "quantity": 1,
  "book_format": "PRINT",
  "grade": "9.8",
  "grading_company": "CGC",
  "purchase_date": "2024-01-15",
  "purchase_price": "4.99",
  "purchase_store": "Local Comic Shop",
  "storage_location": "Long Box 3",
  "notes": "First printing"
}
```

**Request Fields:**

- `issue_id` - Required. The Metron issue ID to add
- `quantity` - Optional. Number of copies owned (default: `1`)
- `book_format` - Optional. `PRINT`, `DIGITAL`, or `BOTH` (default: `PRINT`)
- `grade` - Optional. CGC-scale grade (`0.5` to `10.0`)
- `grading_company` - Optional. `CGC`, `CBCS`, or `PGX` (leave blank for a user-assessed grade)
- `purchase_date` - Optional. Date the issue was purchased
- `purchase_price` - Optional. Price paid
- `purchase_price_currency` - Optional. ISO currency code (default: `USD`)
- `purchase_store` - Optional. Store or vendor where purchased
- `storage_location` - Optional. Physical storage location
- `notes` - Optional. Free-text notes

**Response (201 Created / 200 OK):**

Returns the full collection item detail (same shape as `GET /api/collection/{id}/`).

**Status Codes:**

- `201 Created` - Issue was added to the collection
- `200 OK` - Issue was already in the collection; the existing item is returned unchanged
- `400 Bad Request` - Validation error (invalid `issue_id`, out-of-range grade, etc.)
- `401 Unauthorized` - Authentication required

**Examples:**

```bash
# Add an issue with no extra detail
curl -X POST https://metron.cloud/api/collection/add/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{"issue_id": 12345}'

# Add a graded, purchased issue
curl -X POST https://metron.cloud/api/collection/add/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{
    "issue_id": 12345,
    "grade": "9.8",
    "grading_company": "CGC",
    "purchase_price": "49.99",
    "purchase_store": "Local Comic Shop"
  }'
```

---

#### Remove Item Endpoint

**Endpoint:** `DELETE /api/collection/{id}/`

**Purpose:**

- Permanently remove an item from your collection

**Status Codes:**

- `204 No Content` - Item was removed
- `401 Unauthorized` - Authentication required
- `404 Not Found` - Collection item doesn't exist or doesn't belong to the authenticated user

**Examples:**

```bash
curl -X DELETE https://metron.cloud/api/collection/789/ \
  -u "username:password"
```

**Notes:**

- `{id}` is the collection item ID (not the issue ID) — see the `id` field in list/detail responses
- Removal is permanent; there is no way to recover a deleted collection item via the API

---

#### Missing Issues Tracking

The Collection API includes endpoints to help identify gaps in your series runs.

**Missing Series Endpoint:**

`GET /api/collection/missing_series/`

Returns series where you own some issues but are missing others. This helps identify incomplete series runs in your collection.

**Response Fields:**

```json
{
  "id": 123,
  "name": "Amazing Spider-Man",
  "sort_name": "Amazing Spider-Man",
  "year_began": 1963,
  "year_end": null,
  "publisher": {
    "id": 1,
    "name": "Marvel Comics"
  },
  "series_type": {
    "id": 1,
    "name": "Ongoing Series"
  },
  "total_issues": 900,
  "owned_issues": 45,
  "missing_count": 855,
  "completion_percentage": 5.0
}
```

**Field Descriptions:**

- `total_issues` - Total number of issues in the series
- `owned_issues` - Number of issues you own
- `missing_count` - Number of issues you're missing (total - owned)
- `completion_percentage` - Percentage of series owned (0.0 to 100.0)

**Sorting:**

Results are ordered by `missing_count` (descending) then `sort_name` (ascending), showing series with the most gaps first.

**Missing Issues Endpoint:**

`GET /api/collection/missing_issues/{series_id}/`

Returns specific issues from a series that you don't own. Use this to see exactly which issues you're missing from a particular series.

**Response Fields:**

```json
{
  "id": 5432,
  "series": {
    "id": 123,
    "name": "Amazing Spider-Man",
    "volume": 1,
    "series_type": {
      "id": 1,
      "name": "Ongoing Series"
    }
  },
  "number": "100",
  "cover_date": "1971-09-01",
  "store_date": "1971-07-15"
}
```

**Examples:**

```bash
# Get all incomplete series in your collection
GET /api/collection/missing_series/

# Get missing issues for a specific series
GET /api/collection/missing_issues/123/

# Paginate through missing series
GET /api/collection/missing_series/?page=2

# Get missing issues with pagination
GET /api/collection/missing_issues/456/?page=2
```

**Use Cases:**

- **Gap Analysis:** Identify which series you're actively collecting but haven't completed
- **Wishlist Building:** Generate a list of issues to look for at comic shops or conventions
- **Collection Planning:** See completion percentages to prioritize which runs to complete
- **Progress Tracking:** Monitor your progress toward completing series runs

**Notes:**

- Only shows series where you own at least one issue but not all issues
- Series where you own zero issues are not included
- Series where you own all issues are not included
- Missing issues are ordered by cover date and number for easy reference
- Results are paginated (default page size applies)

---

---

#### Scrobble Endpoint

The scrobble endpoint provides a quick way to mark issues as read via the API, perfect for mobile apps or browser extensions.

**Endpoint:** `POST /api/collection/scrobble/`

**Purpose:**

- Instantly mark an issue as read with a single API call
- Automatically creates a collection item if the issue isn't already in your collection
- Adds a new read date to existing items (preserves all previous read dates for re-read tracking)
- Optionally set a rating when scrobbling

**Request Body:**

```json
{
  "issue_id": 12345,
  "date_read": "2026-01-08T14:30:00Z",
  "rating": 4
}
```

**Request Fields:**

- `issue_id` - Required. The Metron issue ID to scrobble
- `date_read` - Optional. Timestamp when issue was read (defaults to current time if omitted)
- `rating` - Optional. Star rating from 1-5

**Response (201 Created - New Item):**

```json
{
  "id": 789,
  "issue": {
    "id": 12345,
    "series_name": "Amazing Spider-Man",
    "number": "300"
  },
  "is_read": true,
  "date_read": "2026-01-08T14:30:00Z",
  "read_dates": [
    "2026-01-08T14:30:00Z"
  ],
  "read_count": 1,
  "rating": 4,
  "created": true,
  "modified": "2026-01-08T14:30:00Z"
}
```

**Response (200 OK - Updated Existing):**

```json
{
  "id": 456,
  "issue": {
    "id": 12345,
    "series_name": "Amazing Spider-Man",
    "number": "300"
  },
  "is_read": true,
  "date_read": "2026-01-08T14:30:00Z",
  "read_dates": [
    "2026-01-08T14:30:00Z",
    "2025-12-15T10:00:00Z",
    "2025-11-01T08:30:00Z"
  ],
  "read_count": 3,
  "rating": 4,
  "created": false,
  "modified": "2026-01-08T14:30:00Z"
}
```

**Response Fields:**

- `created` - Boolean. `true` if a new collection item was created, `false` if existing item was updated
- All other fields match the standard collection item response format

**Status Codes:**

- `201 Created` - New collection item was created and marked as read
- `200 OK` - Existing collection item was updated with new read date
- `400 Bad Request` - Validation error (missing issue_id or no issue with that ID, rating out of range)

**Auto-Creation Behavior:**

When scrobbling an issue not in your collection, a new collection item is automatically created with:

- `quantity`: 1
- `book_format`: DIGITAL
- `is_read`: true
- `date_read`: From request or current timestamp
- `read_dates`: Array with single entry
- `rating`: From request (if provided)

**Read Date Behavior:**

- Scrobbling ADDS a new read date (doesn't replace existing ones)
- All previous read dates are preserved in the `read_dates` array
- The `date_read` field always shows the most recent read
- The `read_count` field shows total number of reads
- Perfect for tracking re-reads over time

**Examples:**

```bash
# Mark issue as read right now
curl -X POST https://metron.cloud/api/collection/scrobble/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{"issue_id": 12345}'

# Mark as read with specific date and rating
curl -X POST https://metron.cloud/api/collection/scrobble/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{
    "issue_id": 12345,
    "date_read": "2026-01-08T10:00:00Z",
    "rating": 5
  }'

# Scrobble a re-read (adds to existing read_dates)
curl -X POST https://metron.cloud/api/collection/scrobble/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{
    "issue_id": 12345,
    "date_read": "2026-03-15T20:00:00Z"
  }'
```

**Use Cases:**

- **Reading Tracker Apps:** Mark issues as read immediately after finishing them
- **Browser Extensions:** One-click scrobble while reading digital comics
- **Import Tools:** Bulk import reading history from other services
- **Mobile Apps:** Quick scrobble without full collection interface
- **Re-read Tracking:** Scrobble the same issue multiple times to track re-reads

**Validation:**

- `issue_id` must reference an existing issue in the Metron database
- `rating` must be between 1 and 5 (inclusive) if provided
- `date_read` must be a valid ISO 8601 datetime string if provided

---

#### Update Rating Endpoint

A minimal update endpoint for changing a collection item's personal rating without touching read-tracking data.

**Endpoint:** `PATCH /api/collection/{id}/` (or `PUT /api/collection/{id}/`)

**Purpose:**

- Set or change the star rating on an existing collection item
- Does not create, modify, or remove any `read_dates` entries
- Does not affect `is_read` or `date_read` - use the [scrobble endpoint](#scrobble-endpoint) for read tracking

**Request Body:**

```json
{
  "rating": 5
}
```

**Request Fields:**

- `rating` - The only editable field. Star rating from 1-5, or `null` to clear the rating.

Any other fields included in the request body (e.g. `is_read`, `date_read`, `quantity`) are ignored - this endpoint only accepts `rating`.

**Response (200 OK):**

```json
{
  "id": 789,
  "rating": 5,
  "modified": "2026-01-08T14:30:00Z"
}
```

**Status Codes:**

- `200 OK` - Rating was updated
- `400 Bad Request` - Validation error (rating out of range)
- `401 Unauthorized` - Authentication required
- `404 Not Found` - Collection item doesn't exist or doesn't belong to the authenticated user

**Examples:**

```bash
# Set a rating
curl -X PATCH https://metron.cloud/api/collection/789/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{"rating": 5}'

# Clear a rating
curl -X PATCH https://metron.cloud/api/collection/789/ \
  -u "username:password" \
  -H "Content-Type: application/json" \
  -d '{"rating": null}'
```

**Validation:**

- `rating` must be between 1 and 5 (inclusive), or `null`

---

**Notes:**

- Collection items are private - each user can only access their own collection
- Adding an issue via the [add endpoint](#add-item-endpoint) does not mark it as read; use the [scrobble endpoint](#scrobble-endpoint) to add and mark read in one call
- Removing an item via `DELETE /api/collection/{id}/` is permanent and cannot be undone via the API
- The `grading_company` field can be empty for user-assessed grades (non-professionally graded comics)
- The `quantity` field allows tracking multiple copies of the same issue
- Statistics are calculated in real-time from the user's current collection
- Format counts in stats show the raw choice value (PRINT, DIGITAL, BOTH) not the display name
- Multiple read dates are supported - comics can be re-read and each read is tracked separately
- The `is_read` and `date_read` fields are automatically synchronized from the `read_dates` array
- Read tracking (`is_read`, `date_read`, `read_dates`) is only writable through the [scrobble endpoint](#scrobble-endpoint); the collection update endpoint only accepts `rating`

---

### Pull List

Track ongoing comic book series a user is following — the digital equivalent of a comic shop pull list.

**Base Path:** `/api/pull_list/`

**Actions:**

- `GET /api/pull_list/` — Retrieve the authenticated user's pull list metadata
- `GET /api/pull_list/series/` — List series on the pull list
- `POST /api/pull_list/series/add` — Add a series to the pull list
- `DELETE /api/pull_list/series/{series_id}/remove` — Remove a series from the pull list
- `GET /api/pull_list/issues/` — List issues from series on the pull list

**Authentication:**

- **Required:** All pull list endpoints require authentication
- **Access:** Users can only access their own pull list

**List Response Fields (`GET /api/pull_list/`):**

```json
{
  "id": 1,
  "series_count": 12,
  "series_url": "https://metron.cloud/api/pull_list/series/",
  "modified": "2026-05-01T10:00:00Z"
}
```

**Series Response Fields (`GET /api/pull_list/series/`):**

```json
{
  "count": 12,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 7,
      "series": {
        "id": 123,
        "series": "Amazing Spider-Man (1963)",
        "year_began": 1963,
        "year_end": null,
        "volume": 1,
        "modified": "2025-01-15T10:30:00Z"
      },
      "added_on": "2026-04-15T09:30:00Z"
    }
  ]
}
```

**Add Series (`POST /api/pull_list/series/add`):**

Request body:

```json
{
  "series_id": 123
}
```

- Returns `201 Created` with the pull list series entry if the series was added
- Returns `200 OK` with the existing entry if the series was already on the list
- Returns `400 Bad Request` if `series_id` is missing or not an integer
- Returns `404 Not Found` if the series does not exist

**Remove Series (`DELETE /api/pull_list/series/{series_id}/remove`):**

- Returns `204 No Content` on success
- Returns `404 Not Found` if the series is not on the pull list

**Issues (`GET /api/pull_list/issues/`):**

Returns a paginated list of issues belonging to series on the pull list, ordered by store date then series name.

Query parameters:

| Parameter | Type | Description |
|-----------|------|-------------|
| `store_date_after` | `YYYY-MM-DD` | Return issues with a store date on or after this date (inclusive) |
| `store_date_before` | `YYYY-MM-DD` | Return issues with a store date on or before this date (inclusive) |

A date that isn't in `YYYY-MM-DD` format returns `400 Bad Request` naming the parameter.

Example response:

```json
{
  "count": 3,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 456,
      "series": {
        "name": "Amazing Spider-Man",
        "volume": 1,
        "year_began": 1963
      },
      "number": "42",
      "issue": "Amazing Spider-Man (1963) #42",
      "cover_date": "2026-05-01",
      "store_date": "2026-04-30",
      "image": "https://metron.cloud/media/issue/cover.jpg",
      "modified": "2026-04-20T08:00:00Z"
    }
  ]
}
```

Note: `cover_hash` is omitted from this endpoint — it is only available via the standard issue endpoints.

**Notes:**

- The pull list is created automatically on first access — no setup required
- Each user has exactly one pull list
- Pull lists are private and only accessible to their owner

---

### Wish List

Track specific comic book issues a user wants to acquire, with priority, condition goals, budget limits, and acquisition status.

**Base Path:** `/api/wish_list/`

**Actions:**

- `GET /api/wish_list/` — Retrieve the authenticated user's wish list metadata
- `GET /api/wish_list/items/` — List items on the wish list
- `POST /api/wish_list/items/add` — Add an issue to the wish list
- `POST /api/wish_list/items/{item_id}/acquire` — Mark an item as acquired and add it to the collection
- `DELETE /api/wish_list/items/{item_id}/remove` — Remove an item from the wish list

**Authentication:**

- **Required:** All wish list endpoints require authentication
- **Access:** Users can only access their own wish list

**List Response Fields (`GET /api/wish_list/`):**

```json
{
  "id": 1,
  "item_count": 8,
  "items_url": "https://metron.cloud/api/wish_list/items/",
  "modified": "2026-05-10T14:22:00Z"
}
```

**Item Response Fields (`GET /api/wish_list/items/`):**

```json
{
  "count": 8,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 42,
      "issue": {
        "id": 5001,
        "series": {
          "id": 789,
          "name": "Amazing Fantasy",
          "volume": 1
        },
        "number": "15",
        "cover_date": "1962-08-01"
      },
      "status": "Wanted",
      "priority": 1,
      "desired_grade": "6.0",
      "modified": "2026-05-10T14:22:00Z"
    }
  ]
}
```

**Add Item (`POST /api/wish_list/items/add`):**

Request body:

```json
{
  "issue_id": 5001,
  "priority": 1,
  "desired_grade": "6.0",
  "max_price": "500.00",
  "max_price_currency": "GBP",
  "notes": "First appearance of Spider-Man"
}
```

All fields except `issue_id` are optional. Priority defaults to `3` and `max_price_currency` defaults to `USD` if omitted.

The response includes the full item fields:

```json
{
  "id": 42,
  "issue": {"id": 5001, "series": {"id": 789, "name": "Amazing Fantasy", "volume": 1}, "number": "15", "cover_date": "1962-08-01"},
  "status": "Wanted",
  "priority": 1,
  "desired_grade": "6.0",
  "max_price": "500.00",
  "max_price_currency": "GBP",
  "notes": "First appearance of Spider-Man",
  "added_on": "2026-05-19T10:00:00Z",
  "modified": "2026-05-19T10:00:00Z"
}
```

- `max_price_currency` is `null` in the response when no `max_price` is set
- Returns `201 Created` with the full item if it was added
- Returns `200 OK` with the existing item if the issue was already on the list
- Returns `400 Bad Request` if `issue_id` refers to a non-existent issue

**Acquire Item (`POST /api/wish_list/items/{item_id}/acquire`):**

Marks the item as acquired, records purchase details, and creates a `CollectionItem` for the user.

Request body (all fields optional):

```json
{
  "purchase_date": "2026-05-17",
  "purchase_price": "320.00",
  "purchase_price_currency": "GBP",
  "purchase_store": "Local Comic Shop",
  "notes": "VG copy, slight water stain"
}
```

- `purchase_price_currency` accepts `USD`, `GBP`, `EUR`, or `ITL` and defaults to `USD` if omitted

Response:

```json
{
  "wish_list_item_id": 42,
  "collection_item_id": 987,
  "created": true,
  "status": "Acquired"
}
```

- `created` is `true` if a new collection item was created, `false` if the issue was already in the collection
- Returns `404 Not Found` if the item does not belong to the authenticated user

**Remove Item (`DELETE /api/wish_list/items/{item_id}/remove`):**

- Returns `204 No Content` on success
- Returns `404 Not Found` if the item does not belong to the authenticated user

**Status Values:**

| Value | Meaning |
| ------- | --------- |
| `Wanted` | Actively looking for this issue |
| `Found` | Located a copy but not yet purchased |
| `Acquired` | Purchased; collection item created |

**Notes:**

- The wish list is created automatically on first access — no setup required
- Each user has exactly one wish list
- Wish lists are private and only accessible to their owner
- Acquiring an item is idempotent: if the issue is already in the collection, the existing collection item is left unchanged and `created` returns `false`

---

### Reading List

User-created reading lists that organize issues in a specific reading order.

**Base Path:** `/api/reading_list/`

**Actions:**

- `GET /api/reading_list/` - List accessible reading lists
- `GET /api/reading_list/{id}/` - Retrieve reading list details
- `GET /api/reading_list/{id}/items/` - Get issues in a reading list
- `POST /api/reading_list/` - Create a reading list
- `PATCH /api/reading_list/{id}/` (or `PUT`) - Edit a reading list
- `DELETE /api/reading_list/{id}/` - Delete a reading list
- `POST /api/reading_list/{id}/items/add/` - Add issues to a reading list
- `PATCH /api/reading_list/{id}/items/{item_id}/update/` - Move an item or change its issue type
- `DELETE /api/reading_list/{id}/items/{item_id}/remove/` - Remove an item from a reading list
- `PUT /api/reading_list/{id}/items/order/` - Put every item of a reading list in a new order
- `PATCH /api/reading_list/{id}/items/update/` - Change the issue type of several items at once
- `POST /api/reading_list/{id}/items/remove/` - Remove several items at once

**Creating and Editing Lists:**

A new list is owned by the authenticated user. `PATCH` accepts any subset of the fields; the response to both is the full detail representation.

```json
{
  "name": "Secret Wars (2015)",
  "desc": "The complete event with tie-ins",
  "list_type": "EVENT",
  "is_private": false
}
```

- `name` - Required on create. The list's owner can't have two lists with the same name and `attribution_source`; a clash returns `400 Bad Request`
- `desc` - Description (optional)
- `list_type` - List type code (optional, default `EVENT`)
- `is_private` - Boolean (optional, default `false`)
- `attribution_source`, `attribution_url` - Staff only, as on the site; ignored for other users

Choice fields (`list_type`, `attribution_source`, and an item's `issue_type`) take either the code (`EVENT`) or the display label the read endpoints return (`Event`), matched case-insensitively in any of the site's languages (`Evento` works too), so a value read from the API can be sent back unchanged whatever language it was read in.

**Adding Issues:**

```json
{
  "issue_ids": [5432, 5433, 6120, 5434],
  "position": "end"
}
```

- `issue_ids` - Issue IDs in reading order (required, up to 5,000). Repeated IDs are added once
- `position` - `end` (default) to append, or `beginning` to insert before the existing items

Issues already on the list are skipped, not moved. If any ID doesn't exist, the request fails with `400 Bad Request` naming the missing IDs and nothing is added. Returns `201 Created` if anything was added, otherwise `200 OK`:

```json
{
  "added_count": 3,
  "skipped_issue_ids": [5433],
  "items": [
    { "id": 101, "issue": { "id": 5432, "...": "..." }, "order": 4, "issue_type": "" }
  ]
}
```

`items` holds the newly added items, in the same format as the items endpoint, so their IDs can be used with the update and remove endpoints.

**Updating an Item:**

```json
{
  "order": 1,
  "issue_type": "TIE_IN"
}
```

- `order` - New 1-based position. The rest of the list is renumbered 1..n around it; a position past the end moves the item to the end
- `issue_type` - `PROLOGUE`, `CORE`, `TIE_IN`, `EPILOGUE` (or their labels), or `""` to clear it

`order` here is a position, not a stored value. Moves and removals keep a list numbered 1..n, but a list that hasn't been edited since this was introduced can still have gaps in its `order` values until its next move or removal; if the items endpoint shows gaps, count positions rather than reusing `order` values.

At least one field is required. Returns the updated item.

**Removing an Item:**

Returns `204 No Content`, or `404 Not Found` if the item isn't on this list. The remaining items are renumbered 1..n.

**Bulk Changes:**

Each of these runs in one transaction, so other readers never see a list half-changed, and does the same amount of database work whatever the list's size. Each takes up to 5,000 ids, except that `PUT items/order/` takes as many as the list has items when that's more, since it must list them all.

*Setting the full order (`PUT items/order/`):*

```json
{
  "item_ids": [812, 77, 13, 405]
}
```

- `item_ids` - The IDs of **all** of the list's items, each once, in the new reading order. They are renumbered 1..n. Up to 5,000 IDs, or as many as the list has items if that's more

If any ID isn't an item of this list, any item is left out, or an ID is repeated, the request fails with `400 Bad Request` naming those IDs and nothing changes. This also protects against a stale read: if an item was added or removed since the client fetched the items, the order is refused rather than applied to a list that no longer matches. Returns `204 No Content`; fetch `items_url` to read the result.

*Changing issue types (`PATCH items/update/`):*

```json
[
  { "id": 812, "issue_type": "TIE_IN" },
  { "id": 77, "issue_type": "" }
]
```

- `id` - A reading list item ID
- `issue_type` - As for a single item: a code, its label, or `""` to clear it

All or nothing: an invalid issue type, a repeated ID, or an ID that isn't an item of this list is a `400 Bad Request` and nothing changes. Any other key in an entry, including `order`, is a `400 Bad Request`; use `PUT items/order/` to reorder. Returns `200 OK` with the number of items whose issue type changed:

```json
{
  "updated_count": 2
}
```

*Removing items (`POST items/remove/`):*

```json
{
  "issue_ids": [5432, 5433, 6120]
}
```

- `issue_ids` - Remove the items of these issues (the IDs `items/add/` takes), **or**
- `item_ids` - Remove these reading list items (the IDs the per-item endpoints take)

Give exactly one of the two, otherwise `400 Bad Request`. IDs that match no item of this list are skipped and returned in `skipped_ids`, so a retried request is harmless. The remaining items are renumbered 1..n. Returns `200 OK`:

```json
{
  "removed_count": 2,
  "skipped_ids": [6120]
}
```

This is a `POST`, not a `DELETE` with a body, because some HTTP clients and proxies drop the body of a `DELETE`. `DELETE items/{item_id}/remove/` still removes a single item.

**Filters:**

- `name` - Reading list name (case-insensitive, partial match)
- `user` - User ID (exact match)
- `username` - Username (case-insensitive, partial match)
- `publisher` - Publisher name (case-insensitive, partial match)
- `attribution_source` - Attribution source code (exact match)
- `list_type` - List type code (exact match)
- `is_private` - Boolean, filter by privacy status
- `average_rating__gte` - Minimum average rating (1.0 to 5.0)
- `modified_gt` - Modified after datetime

**List Type Codes:**

- `CREATOR` - Creator
- `EVENT` - Event
- `STORY` - Story
- `CHARACTERS` - Characters
- `TEAMS` - Teams
- `MASTER` - Master

**Attribution Source Codes:**

- `CBRO` - Comic Book Reading Orders
- `CMRO` - Complete Marvel Reading Orders
- `CBH` - Comic Book Herald
- `CBT` - Comic Book Treasury
- `MG` - Marvel Guides
- `HTLC` - How To Love Comics
- `LOCG` - League of ComicGeeks
- `OTHER` - Other

**List Response Fields:**

```json
{
  "id": 1,
  "name": "Secret Wars (2015)",
  "slug": "secret-wars-2015",
  "user": {
    "id": 5,
    "username": "johndoe"
  },
  "list_type": "Event",
  "is_private": false,
  "attribution_source": "CBRO",
  "average_rating": 4.5,
  "rating_count": 12,
  "modified": "2025-01-15T10:30:00Z"
}
```

**Detail Response Fields:**

- All list fields plus:
    - `desc` - Description
    - `image` - Cover image URL (null if not set)
    - `list_type` - Human-readable list type (e.g., "Event", "Story")
    - `attribution_source` - Full attribution source name (e.g., "Comic Book Reading Orders")
    - `attribution_url` - URL to source
    - `previous` - Reading list that comes before this one in a reading order (null if none), with `id` and `name`
    - `next` - Reading list that comes after this one in a reading order (null if none), with `id` and `name`
    - `average_rating` - Average rating from all users (1.0 to 5.0, null if no ratings)
    - `rating_count` - Total number of user ratings
    - `items_url` - URL to fetch reading list items
    - `resource_url` - Link to web UI

**Items Response Fields:**

```json
{
  "id": 101,
  "issue": {
    "id": 5432,
    "series": {
      "id": 789,
      "name": "Secret Wars",
      "volume": 1,
      "series_type": {
        "id": 1,
        "name": "Mini-Series"
      }
    },
    "number": "1",
    "cover_date": "2015-07-01",
    "store_date": "2015-05-06",
    "cv_id": 123456,
    "gcd_id": null,
    "modified": "2025-01-10T14:20:00Z"
  },
  "order": 1,
  "issue_type": "Core Issue"
}
```

**Field Descriptions:**

- `id` - Reading list item ID
- `issue` - Nested issue object with series details
- `order` - Position in the reading list (ascending)
- `issue_type` - Categorization of issue's role in the reading list (optional)

**Issue Type Values:**

The `issue_type` field categorizes an issue's narrative role within the reading list:

- `"Prologue"` - Setup or prelude issues that introduce the story
- `"Core Issue"` - Main storyline issues essential to the narrative
- `"Tie-In"` - Related issues that supplement the main story
- `"Epilogue"` - Conclusion or aftermath issues that wrap up the story
- `""` (empty string) - No categorization assigned

This field helps readers understand which issues are essential versus supplementary.

**Permissions:**

*List Endpoint:*

- **Unauthenticated users:** Returns 401 Unauthorized
- **Authenticated users:** Public lists + own lists (public and private)
- **Admin users and "reading list editor" members:** Public lists + own lists + Metron user's lists

*Detail/Items Endpoints:*

A user can access a reading list if:

- The list is public (is_private=false), OR
- The user owns the list, OR
- The user is an admin or in the "reading list editor" group AND the list belongs to the "Metron" user

Access denied returns `404 Not Found`.

*Write Endpoints:*

Any authenticated user can create a list. Editing, deleting, and changing the items of a list follow the same rules as the website: a user can manage their own lists, and staff and members of the "reading list editor" group can also manage the "Metron" user's lists.

- A list the user can't see returns `404 Not Found`
- A list the user can see but not manage returns `403 Forbidden`

**Pagination:**

- Default page size: 50 items per page for lists and items
- Items are ordered by the `order` field

**Examples:**

```bash
# List all accessible reading lists
GET /api/reading_list/

# Find public reading lists
GET /api/reading_list/?is_private=false

# Find lists by username
GET /api/reading_list/?username=johndoe

# Find lists from Comic Book Reading Orders
GET /api/reading_list/?attribution_source=CBRO

# Find reading lists by publisher
GET /api/reading_list/?publisher=marvel

# Find event reading lists
GET /api/reading_list/?list_type=EVENT

# Find highly-rated reading lists (4+ stars)
GET /api/reading_list/?average_rating__gte=4

# Find quality public reading lists
GET /api/reading_list/?is_private=false&average_rating__gte=4.5

# Get reading list details
GET /api/reading_list/1/

# Get items in a reading list
GET /api/reading_list/1/items/

# Combine multiple filters
GET /api/reading_list/?name=secret&is_private=false&average_rating__gte=3

# Create a list, then add issues to it in reading order
POST /api/reading_list/
{"name": "Secret Wars (2015)", "list_type": "EVENT"}

POST /api/reading_list/1/items/add/
{"issue_ids": [5432, 5433, 6120, 5434]}

# Move item 101 to the top and mark it as a prologue
PATCH /api/reading_list/1/items/101/update/
{"order": 1, "issue_type": "PROLOGUE"}

# Remove item 101
DELETE /api/reading_list/1/items/101/remove/

# Reorder the whole list at once (every item id, in the new order)
PUT /api/reading_list/1/items/order/
{"item_ids": [104, 101, 103, 102]}

# Mark several items at once
PATCH /api/reading_list/1/items/update/
[{"id": 101, "issue_type": "PROLOGUE"}, {"id": 104, "issue_type": "EPILOGUE"}]

# Remove several issues at once
POST /api/reading_list/1/items/remove/
{"issue_ids": [5433, 6120]}
```

**Rating System:**

- **Community Ratings:** Users can rate public reading lists with 1-5 stars
- **average_rating:** Average of all user ratings (1.0 to 5.0, null if no ratings)
- **rating_count:** Total number of ratings submitted
- **Filtering by Quality:** Use `average_rating__gte` to discover highly-rated lists
- **Rating Restrictions:** Users cannot rate their own lists or private lists

**Notes:**

- When filtering, use attribution source codes (e.g., `CBRO`) and list type codes (e.g., `EVENT`). In detail responses, the human-readable values are returned (e.g., "Comic Book Reading Orders", "Event")
- Items endpoint excludes `image` and `cover_hash` from issue data for performance
- Some lists belong to a special "Metron" user account representing curated/official reading orders
- Admin users have special access to Metron user's lists
- Rating data is calculated in real-time from user ratings

---

### Supporting Resources

#### Role

Creator roles (e.g., Writer, Penciller, Inker).

**Base Path:** `/api/role/`

**Actions:**

- `GET /api/role/` - List all roles (read-only)

**Filters:**

- `name` - Role name (case-insensitive, partial match)
- `modified_gt` - Modified after datetime

**Response Fields:**

```json
{
  "id": 1,
  "name": "Writer"
}
```

---

#### Series Type

Types of comic series (e.g., Ongoing, Mini-Series, One-Shot).

**Base Path:** `/api/series_type/`

**Actions:**

- `GET /api/series_type/` - List all series types (read-only)

**Filters:**

- `name` - Series type name (case-insensitive, partial match)
- `modified_gt` - Modified after datetime

**Response Fields:**

```json
{
  "id": 1,
  "name": "Ongoing Series"
}
```

---

#### Credit

Creator credits for issues.

**Base Path:** `/api/credit/`

**Actions:**

- `POST /api/credit/` - Create new credits (requires editor or admin, bulk creation supported)

**Request Format:**

```json
[
  {
    "issue": 123,
    "creator": 456,
    "role": [1, 2]
  }
]
```

**Notes:**

- Accepts arrays for bulk creation
- `issue` - Issue ID
- `creator` - Creator ID
- `role` - Array of role IDs

---

#### Variant

Variant covers for issues.

**Base Path:** `/api/variant/`

**Actions:**

- `POST /api/variant/` - Create new variant (requires editor or admin, requires image upload)
- `PUT/PATCH /api/variant/{id}/` - Update variant (requires editor or admin)

**Fields:**

- `issue` - Parent issue ID. An issue can have at most 100 variants; adding one past that returns a 400.
- `name` - Variant name
- `price` - Cover price amount as a decimal string (e.g. `"3.99"`). See `price_currency` for the currency.
- `price_currency` - ISO 4217 currency code for the cover price (e.g. `"USD"`, `"GBP"`, `"EUR"`, `"ITL"`)
- `sku` - Distributor SKU
- `upc` - UPC code
- `image` - Variant cover image

---

## Filtering

### Common Filter Patterns

**Name Searching:**

- Case-insensitive partial matching
- Accent-insensitive (unaccent lookup)
- Example: `?name=spider` matches "Spider-Man", "spider-woman"

**Series Name Searching:**

- Searches for all words in the query
- Example: `?series_name=amazing spider-man` requires all three words

**Date Filtering:**

- `modified_gt` - Find items modified after a specific datetime
- Format: ISO 8601 (YYYY-MM-DDTHH:MM:SSZ)
- Example: `?modified_gt=2025-01-01T00:00:00Z`

**Date Range Filtering:**

- `{field}_range_after` - On or after date
- `{field}_range_before` - On or before date
- Example: `?store_date_range_after=2025-01-01&store_date_range_before=2025-01-31`

**Boolean Filters:**

- `missing_cv_id` - True/false for missing Comic Vine IDs
- `missing_gcd_id` - True/false for missing GCD IDs
- Example: `?missing_cv_id=true`

**Combining Filters:**
Multiple filters can be combined with `&`:

```bash
GET /api/issue/?series_name=spider-man&cover_year=2024&publisher_name=marvel
```

---

## Pagination

All list endpoints return paginated responses.

**Response Structure:**

```json
{
  "count": 1500,
  "next": "https://metron.cloud/api/issue/?page=2",
  "previous": null,
  "results": [...]
}
```

**Fields:**

- `count` - Total number of items
- `next` - URL to next page (null if last page)
- `previous` - URL to previous page (null if first page)
- `results` - Array of items for current page

**Navigation:**

```bash
# First page (default)
GET /api/issue/

# Second page
GET /api/issue/?page=2

# With filters
GET /api/issue/?series_name=spider-man&page=3
```

**Page Size:**

- Default page size varies by endpoint (100 items)

---

## Error Handling

### Common HTTP Status Codes

**Success Codes:**

- `200 OK` - Request succeeded
- `201 Created` - Resource created successfully
- `204 No Content` - Delete succeeded
- `304 Not Modified` - Resource has not changed since the time specified in the `If-Modified-Since` header (see [Conditional Requests](#conditional-requests))

**Client Error Codes:**

- `400 Bad Request` - Invalid request data
- `401 Unauthorized` - Authentication required
- `403 Forbidden` - Insufficient permissions
- `404 Not Found` - Resource doesn't exist

**Server Error Codes:**

- `500 Internal Server Error` - Server error

### Error Response Format

```json
{
  "detail": "Error message describing what went wrong"
}
```

**Field Validation Errors:**

```json
{
  "field_name": ["Error message for this field"],
  "another_field": ["Another error message"]
}
```

### Common Errors

**401 Unauthorized:**

```json
{
  "detail": "Authentication credentials were not provided."
}
```

Solution: Include authentication credentials in your request.

**403 Forbidden:**

```json
{
  "detail": "You do not have permission to perform this action."
}
```

Solution: Ensure you have the required permissions for this operation.

**404 Not Found:**

```json
{
  "detail": "Not found."
}
```

Solution: Check that the resource ID is correct.

---

## Conditional Requests

Detail endpoints (retrieving a single resource by ID) support HTTP conditional requests using the `Last-Modified` and `If-Modified-Since` headers. This allows clients to avoid downloading data that has not changed, saving bandwidth and improving performance.

### How It Works

1. When you retrieve a resource, the response includes a `Last-Modified` header with the timestamp of the last modification.
2. On subsequent requests, include the `If-Modified-Since` header with the value from the previous `Last-Modified` header.
3. If the resource has not been modified since that time, the API returns `304 Not Modified` with no response body.
4. If the resource has been modified, the API returns `200 OK` with the full response as usual.

### Supported Endpoints

Conditional requests are supported on the following endpoints:

**Detail endpoints:**

- `GET /api/arc/{id}/`
- `GET /api/character/{id}/`
- `GET /api/creator/{id}/`
- `GET /api/imprint/{id}/`
- `GET /api/issue/{id}/`
- `GET /api/publisher/{id}/`
- `GET /api/series/{id}/`
- `GET /api/team/{id}/`
- `GET /api/universe/{id}/`
- `GET /api/reading_list/{id}/`
- `GET /api/collection/{id}/`

**Issue list endpoints:**

- `GET /api/arc/{id}/issue_list/`
- `GET /api/character/{id}/issue_list/`
- `GET /api/series/{id}/issue_list/`
- `GET /api/team/{id}/issue_list/`

**Reading list items endpoint:**

- `GET /api/reading_list/{id}/items/`

**Note:** General list endpoints (`GET /api/{resource}/`) do not support conditional requests.

**Tip:** Since a parent object's `modified` timestamp is updated whenever its issues change (added, edited, or removed), you can use conditional requests on the parent detail endpoint (e.g. `GET /api/arc/{id}/`) to detect whether the issue list has changed, without needing to call the `issue_list/` endpoint at all. The same applies to reading lists: the `GET /api/reading_list/{id}/` detail endpoint is updated whenever an item is added to or removed from the list, so you can use it to detect changes without calling the `items/` endpoint.

### Example

```bash
# First request: retrieve the resource and note the Last-Modified header
curl -i -X GET https://metron.cloud/api/issue/12345/ \
  -u "username:password"

# Response headers include:
# HTTP/1.1 200 OK
# Last-Modified: Wed, 12 Feb 2026 10:30:00 GMT
# ...

# Subsequent request: include If-Modified-Since header
curl -i -X GET https://metron.cloud/api/issue/12345/ \
  -u "username:password" \
  -H "If-Modified-Since: Wed, 12 Feb 2026 10:30:00 GMT"

# If unchanged, the response is:
# HTTP/1.1 304 Not Modified
# (no body)
```

### Python Example

```python
import requests

session = requests.Session()
session.auth = ("username", "password")

# First request
resp = session.get("https://metron.cloud/api/issue/12345/")
last_modified = resp.headers["Last-Modified"]

# Subsequent request with conditional header
resp = session.get(
    "https://metron.cloud/api/issue/12345/",
    headers={"If-Modified-Since": last_modified},
)

if resp.status_code == 304:
    print("Resource has not changed, use cached data")
else:
    data = resp.json()
```

---

## Rate Limiting

The API implements rate limiting to ensure fair usage. Rate limit details:

- Limits are applied per user/IP address
- Rate limit information is included in response headers:
    - `X-RateLimit-Burst-Limit` / `X-RateLimit-Sustained-Limit` - Requests allowed per time period
    - `X-RateLimit-Burst-Remaining` / `X-RateLimit-Sustained-Remaining` - Requests remaining
    - `X-RateLimit-Burst-Reset` / `X-RateLimit-Sustained-Reset` - Unix timestamp when the limit resets

If you exceed the rate limit, you'll receive a `429 Too Many Requests` response.

**See [RATELIMIT.md](RATELIMIT.md) for a full guide to the rate limit headers, the 429 response, and client examples in Python, Go, C#, and JavaScript.**

---

## Additional Resources

### Interactive Documentation

- **Swagger UI:** `/docs/` - Interactive API documentation with test capabilities
- **OpenAPI Schema:** `/api/schema/` - Machine-readable API specification

### Web Interface

- **Browse Comics:** Visit the main site to browse the database
- **API Authentication:** `/api-auth/login/` - Log in for session authentication

### External Integrations

The API supports mapping to external databases:

- **Comic Vine:** Use `cv_id` fields for Comic Vine integration
- **Grand Comics Database:** Use `gcd_id` fields for GCD integration

### Best Practices

1. **Use Filtering:** Apply filters to reduce response size and improve performance
2. **Respect Rate Limits:** Implement backoff strategies if rate limited
3. **Handle Pagination:** Process all pages when retrieving complete datasets
4. **Cache Responses:** Cache data when appropriate to reduce API calls
5. **Use Conditional Requests:** Use `If-Modified-Since` headers on detail endpoints to avoid re-downloading unchanged resources (see [Conditional Requests](#conditional-requests))
6. **Use Modified Dates:** Use `modified_gt` to sync only changed data
7. **Include User-Agent:** Identify your application in the User-Agent header
8. **Handle Errors Gracefully:** Implement proper error handling and retries

### Example Client Code

**Python:**

```python
import requests


class MetronAPI:
    def __init__(self, base_url, username, password):
        self.base_url = base_url
        self.auth = (username, password)

    def get_issues(self, **filters):
        response = requests.get(f"{self.base_url}/issue/", auth=self.auth, params=filters)
        response.raise_for_status()
        return response.json()

    def get_all_pages(self, endpoint, **filters):
        """Get all pages of results"""
        results = []
        url = f"{self.base_url}/{endpoint}/"

        while url:
            response = requests.get(url, auth=self.auth, params=filters)
            response.raise_for_status()
            data = response.json()
            results.extend(data["results"])
            url = data["next"]
            filters = {}  # Clear params after first request

        return results


# Usage
api = MetronAPI("https://metron.cloud/api", "your-username", "your-password")
issues = api.get_issues(series_name="spider-man", cover_year=2024)
```

**JavaScript:**

```javascript
class MetronAPI {
  constructor(baseUrl, username, password) {
    this.baseUrl = baseUrl;
    const credentials = btoa(`${username}:${password}`);
    this.headers = {
      'Authorization': `Basic ${credentials}`,
      'Content-Type': 'application/json'
    };
  }

  async getIssues(filters = {}) {
    const params = new URLSearchParams(filters);
    const response = await fetch(
      `${this.baseUrl}/issue/?${params}`,
      { headers: this.headers }
    );

    if (!response.ok) {
      throw new Error(`API Error: ${response.status}`);
    }

    return await response.json();
  }

  async *getAllPages(endpoint, filters = {}) {
    let url = `${this.baseUrl}/${endpoint}/`;
    const params = new URLSearchParams(filters);

    while (url) {
      const response = await fetch(
        `${url}${url.includes('?') ? '&' : '?'}${params}`,
        { headers: this.headers }
      );

      if (!response.ok) {
        throw new Error(`API Error: ${response.status}`);
      }

      const data = await response.json();
      yield data.results;
      url = data.next;
    }
  }
}

// Usage
const api = new MetronAPI('https://metron.cloud/api', 'your-username', 'your-password');
const issues = await api.getIssues({ series_name: 'spider-man', cover_year: 2024 });
```

---

## Support and Feedback

For questions, issues, or feature requests:

- **GitHub Issues:** Report bugs or request features
- **Documentation:** Refer to the Swagger UI at `/docs/` for endpoint details
- **Web Interface:** Use the main site for browsing and manual data entry

---

## Changelog

### Version 1.13

- Added `cover_hash_near` and `cover_hash_max_distance` filters to the Issue endpoint: find issues whose main cover's perceptual hash is within a Hamming distance (0-20, default 10) of a supplied 16-character hex hash, sorted closest first. See **Cover Hash** under [Issue](#issue) for computing a compatible hash
- The Issue endpoint's `upc` and `sku` filters now also match variant covers, returning each matching parent issue once (`upc_starts_with` still matches only the main cover)
- Added `desc_is_solicitation` field to the Issue detail endpoint and a matching filter on the Issue list: `true` when `desc` is the publisher's solicitation text. Editors can set it on POST/PUT/PATCH

### Version 1.12

- Added read-only `attribution` field to the Arc, Character, Creator, Imprint, Issue, Publisher, Series, Team, and Universe detail endpoints: a list of `{"source", "url"}` objects naming where descriptive content was adapted from
- Added `cover_date_range_after` and `cover_date_range_before` filters to the Issue endpoint

### Version 1.11

- Added `publisher` (object with `id`/`name`) and `series_type` (object with `id`/`name`) fields to the Series list endpoint
- `GET /api/publisher/{id}/series_list/` now returns the same response shape as the top-level Series list endpoint (previously a separate serializer that omitted `cv_id`, `gcd_id`, `publisher`, and `series_type`)

### Version 1.10

- Italian comics support: Issue and Variant `price` fields now support larger cover price amounts (up to 6 digits before the decimal point)
- `EUR` and `ITL` are now accepted alongside `USD` and `GBP` everywhere a currency code is written: Issue/Variant `price_currency`, and Wish List `max_price_currency` / `purchase_price_currency`
- Documented previously-undocumented `price`/`price_currency` fields on the Variant endpoint
- Added `alt_names` field and filter to Publisher endpoint (array of alternative publisher names)
- Added `q` quick search filter to Publisher endpoint (searches both `name` and `alt_names`)
- Added `language` field and filter to Series endpoint (ISO 639-1 code, defaults to `"en"`)
- Issue detail endpoint's nested `series` object now includes `language`

### Version 1.9

- Added `POST /api/collection/add/` to add an issue to the collection without marking it as read
- Added `DELETE /api/collection/{id}/` to remove an item from the collection

### Version 1.8

- Added token authentication (`Authorization: Bearer <token>`) as an alternative to Basic Authentication; manage tokens from your account page's API Tokens section

### Version 1.7

- Added `CREATOR` list type to Reading List endpoint

### Version 1.6

- Added Wish List endpoints
- Added Pull List endpoints

### Version 1.5

- Added `character_id`, `team_id`, and `universe_id` filters to Issue endpoint
- Added `role_id` filter to Issue and Series endpoints (accepts a single ID or multiple comma-separated IDs)
- Added `imprint_id`, `character_id`, `team_id`, and `universe_id` filters to Series endpoint

### Version 1.4

- Added `year_end` field to Series list endpoint (nullable; present when a series has ended)

### Version 1.3

- Added `creator_id` filter to Issue endpoint (filters issues with a credit for the given creator)
- Added `creator_id` filter to Series endpoint (filters series containing at least one issue credited to the given creator)

### Version 1.2

- UK publisher support: `country` field on Publisher now accepts `"GB"` in addition to `"US"`
- Issue `price` field now accepts GBP via `{"amount": 3.99, "currency": "GBP"}` on write
- Issue detail response now includes `price_currency` field

### Version 1.1

- Conditional request support (`If-Modified-Since` / `Last-Modified`) on all detail endpoints

### Version 1.0

- Initial API release
- Support for all major comic book resources
- Advanced filtering and pagination
- Image upload support
- External ID mapping
