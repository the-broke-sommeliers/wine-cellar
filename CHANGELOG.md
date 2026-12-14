# Changelog

All notable changes to this project will be documented in this file.
This project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## 0.16.0 (2026-12-14)

### feat

- **dutch**: added whats new update
- **dutch**: added Dutch translation
- add tasting notes and ai suggestions for tasting notes and food pairings

- add wines per row setting for the wine list

- keep card widths consistent
    
    Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>

- auto-update form on input change
    
    Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>

- support wider screens
    
    Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>

- **wine**: add menu photo mode to ai upload

### fix

- scope ai serializer lookups to request user

- scope vintage lookup in stock add view to request user

- **deps**: update all non-major dependencies
- **deps**: update dependency django to v6.1.4 [security]
- radio buttons for ai adding of a wine

- avoid double submit of auto-submitted filter form

- handle non-object and unexpected errors in ai upload task

- add missing docs+whats new parts

- use different secret for github workflow

- **deps**: update all non-major dependencies
- align filter box with first row of wine cards

- **deps**: update all non-major dependencies

### perf

- **docker**: build static files and translations at image build time

### refactor

- use tom-select's clear_button plugin instead of a hand-rolled one



## 0.15.0 (2026-11-12)

### feat

- add additional food pairing and wine tpe tools to mcp server

- add mcp server for connection to claude desktop ect.

- show the existing wine when trying to add a duplicate in the error message

- the ai assisted wine adding flow now checks and warns for duplicates

- enable proper logging, can be controlled via env


### fix

- **docker**: revert to python 3.14 and pin uv to the image python
- **deps**: update all non-major dependencies
- **deps**: update all non-major dependencies
- **deps**: update all non-major dependencies
- **deps**: update dependency litellm to v1.106.4
- **deps**: update all non-major dependencies
- **deps**: update dependency pillow to v13 [security]
- **deps**: update all non-major dependencies
- **deps**: update dependency fastmcp to v4.1.2 [security]
- **deps**: update all non-major dependencies
- **deps**: update dependency litellm to v1.104.0
- **deps**: update all non-major dependencies
- **deps**: update all non-major dependencies
- improve duplicate detection, use case insensitive name check

- make ai image scan prompt more precise

- some linter issues

- couple of small issues/improvements

- **docker**: fail to start if a migration fails
- don't fail if thumbnail generation fails

- **deps**: update all non-major dependencies
- rename duplicate wines which haven't been folded into another wine as vintage



## 0.14.1 (2026-09-14)

### fix

- broken map on wine detail view

- show vintages on wine card

- **deps**: update all non-major dependencies


## 0.14.0 (2026-09-10)

### feat

- add Federweisser as wine type



## 0.13.0 (2026-09-09)

### BREAKING CHANGE

- With this release wines can now have multiple vintages
    instead of the same wine from different years having to be separate wine
    records. It's recommended to backup your database before upgrading to
    this release as it will attempt to guess and merge different wine
    records which actually are the same wine of a different vintage into
    one.


### feat

- add filters to map view

- introduce a what's changed screen

- split the wine model into a wine and a separate vintage model
    
    BREAKING CHANGE: With this release wines can now have multiple vintages
    instead of the same wine from different years having to be separate wine
    records. It's recommended to backup your database before upgrading to
    this release as it will attempt to guess and merge different wine
    records which actually are the same wine of a different vintage into
    one.


### fix

- filter showing collapsible sign on big screens

- filter buttons misaligned on screens <= 480px

- tom-select shouldn't load deferred

- **deps**: update dependency django to v6.1.1
- **deps**: update dependency django-allauth to v65.19.2
- vintage menu breakpoints

- **deps**: update dependency litellm to v1.99.0
- button labels



## 0.12.1 (2026-08-30)

### fix

- size form field not accepting decimal comma

- **deps**: update dependency litellm to v1.98.0


## 0.12.0 (2026-08-29)

### feat

- migrate to Django 6.1


### fix

- **deps**: update dependency @maplibre/maplibre-gl-leaflet to v0.1.4
- **deps**: update dependency barcode-detector to v3.2.2
- **deps**: update dependency litellm to v1.97.0
- SSO button styling

- **deps**: update dependency litellm to v1.96.2
- **deps**: update dependency django-allauth to v65.19.1
- set email tls to False if not set in .env.prod to avoid confusion

- inline EMAIL_ settings to prevent Django from throwing an error

- some inefficient database queries


### refactor

- replace react barcode scanenr package with local implementation



## 0.11.0 (2026-08-20)

### BREAKING CHANGE

- email verification for regular sign-ups defaults to
    optional now. If you currently allow signups and want email verification
    change it to `mandatory` in your `.env.prod`.


### feat

- expose more SSO allauth settings


### fix

- default email verification for regular sign-ups is now optional
    
    BREAKING CHANGE: email verification for regular sign-ups defaults to
    optional now. If you currently allow signups and want email verification
    change it to `mandatory` in your `.env.prod`.

- **deps**: update dependency litellm to v1.96.0
- **deps**: update dependency django to v6.1
- reenable python 3.14 as litellm finally supports it



## 0.10.0 (2026-08-13)

### feat

- show button to django admin to staff/superusers

- add real event loggign (wine add/remove, bottle open/consume/remove):

- add option to add multiple bottles at once, add visual slot picker for shelves

- add initial swedish translation

- improve storage view with new features
    
    - add option to swap row and column in storage detail view
    - add option to name rows and columns (e.g. by Spain, 2012)

- improve AI workflow
    
    - add better validation for ai data, reprompt if necessary
    - do ai queries in background, with proper timeout

- show preview when reusing ai upload images

- add storage to filters

- show better message that ai upload pictures will be saved

- add option to use ai uploaded images for created wine


### fix

- remove SECURE_SSL_REDIRECT again as it may cause an endless redirect with a reverse proxy

- force tls for oauth callback urls, add option to pass a domain to the form action csp

- **deps**: update dependency django-allauth to v65.19.0
- **deps**: update dependency django to v6.0.8
- enable renovate for docker dependencies

- possible race condition when adding/swapping a storage item

- **deps**: update turf monorepo to v7.4.0
- **deps**: update dependency litellm to v1.95.0
- uv.lock version

- update translations

- some biome linting errors

- multiple ui issues
    
    - Editing a stock item now returns to the previous view on save (i.e.
      storage or wine detail view) instead of always returning to the wine
      detail view.
    - Non-form field errors are now correctly shown on wine create and edit
      (e.g. when adding a duplicate wine). Previously no error was shown but
      saving failed.
    - Remember the added size when navigating back/forth in the wine adding
      form.
    - Remove the left over stock field from the wine create form.

- make slow litellm import local

- docker dev setup

- **deps**: update dependency litellm to v1.94.1
- add missing terser-plugin

- properly verify ai returned coordinates, try reprompting if incorrect

- mark size field as create again to allow adding custom sizes

- **deps**: update dependency django-filter to v26
- **deps**: update react monorepo to v19.2.8
- **deps**: update dependency litellm to v1.93.0
- **deps**: update font awesome to v7.3.1
- **deps**: update dependency barcode-detector to v3.2.1
- **deps**: update dependency litellm to v1.92.0
- use bugsink recommended settings for sentry sdk

- **deps**: update dependency litellm to v1.91.2
- **deps**: update dependency tom-select to v2.6.2
- **deps**: update dependency litellm to v1.91.1
- **deps**: update dependency django to v6.0.7
- **deps**: update dependency litellm to v1.91.0
- **deps**: update dependency pillow to v12.3.0
- **deps**: update dependency litellm to v1.90.2
- **deps**: update dependency litellm to v1.90.1
- **deps**: update font awesome to v7.3.0
- **deps**: update dependency litellm to v1.90.0
- **deps**: update dependency litellm to v1.89.4

### refactor

- make whole ai upload workflow async

- store ai upload data in cache instead of a get parameter

- use djang-webpack-loader to allow code splitting for smaller bundle size



## 0.9.0 (2026-06-28)

### feat

- **celery**: add a new ENV variable REDIS_URL to be able to pass a custom url to celery

### fix

- fix docker-compose command for dev container

- Dockerfile.prod broken after switch to uv

- handle adding an existing wine more gracefully by showing an error in the form

- **docker**: fix incorrect permission setting for home folder
- **celery**: set correct default config path
- wine creation form not saving new values between steps
    
    When adding select fields which accept new values (grapes, attributes,
    food pairings, source, size) the form would forget those when pressing
    continue. This means that some of those values got lost when you added a
    wine to your cellar.

- **deps**: update dependency litellm to v1.89.3
- **deps**: update dependency litellm to v1.89.2
- add better error handling for ai parsing



## 0.8.1 (2026-06-23)

### fix

- add missing buttons to undo bottle opening and finish a bottle



## 0.8.0 (2026-06-22)

### feat

- **landing page**: show number of bottles in stock
- highlight opened bottles in stock

- add option to mark bottle as opened
    
    Allows to leave a note for what occasion the bottle was opened and get a
    reminder to drink an open bottle if it wasn't finished immediately.


### fix

- error when uploading existing image

- **deps**: update dependency barcode-detector to v3.2.0
- **deps**: update react monorepo


## 0.7.0 (2026-05-29)

### feat

- add back button to wine add form

- show a small warning if a wine is close to it's drink by date

- redesign detail map

- make bottles in storage detail view draggable for easier rearranging

- redesign wine detail page

- make wine images clickable and open in new tab


### fix

- some layout issues on smaller screens

- hide price if none on detail page

- missing margin on login page, move forgot password below field

- disable drag and drop on gridless storage

- inconsistencies across templates and css
    
    - use consistent class names
    - consistent button styling and placement
    - some more various fixes

- some form issues

- some wine list ui issues

- some ui inconsistencies

- auto-open barcode scanner on scanning page, some layout fixes

- **deps**: update dependency tom-select to v2.6.1
- add more missing translations

- **deps**: update react monorepo to v19.2.6
- **deps**: update dependency barcode-detector to v3.1.3

### refactor

- **storage detail**: move location and description value below label
- more form redesign

- redesign scanned barcode page

- redesign edit wine page

- redesign barcode scanner ui

- redesign stock history view

- redesign settings page

- redesign wine create select page

- redesign map page

- redesign storage list page

- redesign base forms



## 0.6.2 (2026-04-28)

### fix

- **deps**: update dependency @turf/turf to v7.3.5
- **deps**: update dependency tom-select to v2.6.0
- **storage**: fix missing permission check for storage edit page
- **deps**: update react monorepo to v19.2.5


## 0.6.1 (2026-04-14)

### fix

- Revert "refactor: move Caddyfile into docker compose to avoid file dependency"
    
    revert the below commit as it won't work with podman.
    
    This reverts commit a188e18d27b0e71afde671837617986ce06f799c.



## 0.6.0 (2026-04-14)

### BREAKING CHANGE

- Move the caddyfile into docker-compose.prod.yml to
    avoid the file dependency. If you've made modifications to the Caddyfile, apply
    them to the config in `docker-compose.prod.yml` instead.


### feat

- add option to scan barcode within add/edit form

- **security**: add content security policy
- **wine**: add option to use ai to extract data from wine label    
    You can now use ai to extract data about a new wine by uploading
    a picture of the front and/or back label. This should make adding
    a new wine much easier. To use this feature you need an api key
    for an api compatible with litellm. Currently gogole also offers
    free api keys with a limited quota for e.g. gemini-2.5-flash.

- **stock**: add edit view for items in stock

### fix

- **csp**: add missing csp for barcode scanner
- **deps**: update dependency barcode-detector to v3.1.2
- adjust csp for maps and image previews

- include purecss locally

- **ai**: dynamically construct values for wine type and category    
    - make ai value parsing a bit more robust

- image upload not working as intended
    
    Uploading images should now work again. Additionally,
    thumbnails will now be properly cleaned up on image
    deletion/replacement.

- only enforce email validation when signup is enabled

- **registration**: require email verification on signup
- **deps**: update babel monorepo to v7.29.2
- **deps**: update dependency barcode-detector to v3.1.1
- **docker**: fix permission issue with selinux
- only import debug toolbar if installed

- **deps**: update dependency barcode-detector to v3.1.0
- **deps**: update dependency tom-select to v2.5.2

### refactor

- **forms**: improve view structure for adding a new wine    
    - fix some small ui quirks

- move Caddyfile into docker compose to avoid file dependency
    
    BREAKING CHANGE: Move the caddyfile into docker-compose.prod.yml to
    avoid the file dependency. If you've made modifications to the Caddyfile, apply
    them to the config in `docker-compose.prod.yml` instead.



## 0.5.0 (2026-02-19)

### BREAKING CHANGE

- django-celery beat has been removed. If you setup custom celery beat schedules via the
    django admin they will no longer work.


### feat

- **language**: enable french    
    thanks @philmassart

- **lang**: add french translation    
    django.po file

- **lang**: add french translation    
    djangojs.po file

- **wine**: add field for region and appellation
- **wine**: add location field to wine    
    The location field allows to set a marker for the origin of the wine
    (e.g. region, vineyard, site) on the map. This location will then be
    used on the global map instead of just showing the marker on the
    country.

- **docker-dev**: add make command to add sample data for development    
    You can run `make docker-fixtures` after starting the containers to
    populate the db with some sample data for development.


### fix

- **deps**: update dependency tom-select to v2.5.1
- **deps**: update font awesome to v7.2.0
- **translations**: auto remove fuzzy translations
- **translations**: ignore static files dir and add extensions for js translations
- **deps**: update dependency @turf/turf to v7.3.4
- **deps**: update dependency tom-select to v2.4.6
- **deps**: update dependency tom-select to v2.4.5
- **deps**: update dependency tom-select to v2.4.4
- **wine form**: fix error in handling region and appellation
- **wine form**: fix image step no longer accessible
- **deps**: update dependency @turf/turf to v7.3.3
- **docker**: fix broken Dockerfile for prod after node update
- **deps**: update react monorepo
- **map**: fix incorrect call to get_map_attributes
- **storage**: don't include deleted bottles in used slots count
- **form**: use NumberInput widget for abv and price    
    This will show the number input on mobile instead of the full keyboard

- **docker-dev**: hot reload of js/css not working
- **filter**: when sorting by price show wines without price last
- **docker-dev**: only run migrations in web container
- **deps**: update babel monorepo to v7.28.6

### refactor

- **celery**: remove django-celery-beat as it's not really maintained and overkill.    
    BREAKING CHANGE: django-celery beat has been removed. If you setup custom celery beat schedules via the
    django admin they will no longer work.

- **ci**: add better name for docs workflow
- format map_choose_point_widget.html



## 0.4.0 (2026-01-15)

### feat

- **stats**: if a stock item has no price, use the price of the wine

### fix

- **docker**: fix DJANGO_ENABLE_SIGNUPS variable not working as intended    
    When `DJANGO_ENABLE_SIGNUPS` is set to "False" it still allowed signups.
    If you didn't want to allow signups please check if any users registered
    in the django-admin under `/admin`.

- **templates**: fix allauth templates not showing errors
- **docker dev**: fix hot reload not working, add missing services for full dev setup
- **docker-dev**: don't flush database on start
- **deps**: update dependency react-barcode-scanner to v4.0.1
- **wine details**: order stock items by storage, row, column

### refactor

- **templates**: remove redundant login template


## 0.3.0 (2026-01-04)

### feat

- **wine**: add sorting by average price and total value statistic    
    - the wine list can now be sorted by the average price of a wine
    - the homepage shows the total value of all bottles in stock

- **stock**: add option to add the bottle price to a stock item    
    - show average price across all bottles of a wine in wine detail view


### fix

- **stock**: make adding a bottle to a previously occupied slot work.
- **deps**: update react monorepo to v19.2.3


## 0.2.0 (2025-12-13)

### feat

- **wine**: allow uploading multiple images of a wine    
    This allows uploading images for front, back, label front, label back.
    Additionally, previews are now shown in the form and images can be
    deleted.

- **auth**: use django-allauth for authentication    
    For now this will allow login via openid_connect. Other providers can be
    added on request. Also adds proper email and password change views.
    
    It also introduces a new setting `ENABLE_SIGNUP` which defaults to `False`.
    To enable signups add/change it in `.env-prod`.


### fix

- **wine_card**: wrap image in a fixed-size container
- **deps**: update react monorepo to v19.2.1
- **wine detail**: fix image carousel buttons not working    
    - use consistent button icons
    - fix template structure and js element querying

- **wine list**: fix filtering getting lost on page change
- **docker**: fix pip not installing optional dependencies
- **deps**: update dependency @babel/runtime to v7.28.4
- **wine_card**: add missing maring-top and make detail container use available space
- **deps**: update dependency barcode-detector to v3.0.8


## 0.1.0 (2025-11-12)

### feat

- **storage**: add a stock history page which lists removed stock items    
    mark stock items as deleted instead of actually deleting them from the db

- **wine**: add orange wine to model with migration

### fix

- **filters**: don't show wines with only deleted stock items
- **deps**: update dependency barcode-detector to v3.0.7
- **stats**: don't count removed bottles
- **storage**: add more validation and tests for the stock add view
- **storage**: fix broken stock adding
- **map**: change boolean value for the popup close button fixes #467

