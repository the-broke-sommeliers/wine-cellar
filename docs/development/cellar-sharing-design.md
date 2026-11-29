# Design: shared cellars (multi-user households)

*Design doc. Written 2026-09-25, revised and implemented 2026-11-25 — see §15 for where the implementation differs. User docs: [Cellars and Sharing](../usage/cellars.md).*

## TL;DR — findings

- **New first-class `Cellar` model** owns stock (`Storage` and everything in it). Every user gets one personal `Cellar` at signup, so single-user behavior is unchanged by default.
- **Wine records are linked to cellars, not owned by one.** A `CellarWine(cellar, wine)` link table replaces a `Wine.cellar` FK. "Add this wine to cellar B" creates a link, not a copy, so one record can appear in several cellars without duplicates or drift (§3).
- **Visibility is derived, not stored.** You see a wine if it is linked to a cellar you belong to; you see stock, prices and history only from storages in your cellars; you see notes only from people you share a cellar with that links this wine (§4). Leaving a cellar automatically hides what you only saw through it.
- **Stock in a cellar implies a link to that cellar.** Putting a bottle into your own storage links its wine to your own cellar. Leaving a shared cellar or someone else deleting a wine can never strand or destroy your bottles (§4).
- **Lookup vocab becomes instance-wide** (`Grape`, `Region`, …). "Pinot Noir" is not private, and per-cellar vocab would make linked wines reference another cellar's rows (§2).
- **Personal opinions move off the shared record.** `Vintage.rating`, `comment` and `tasting_notes` move to a per-user `VintageNote` (§7). `Wine`/`Vintage` hold only facts.
- **Duplicates:** matching runs across all wines visible to the user and offers "link" instead of "create". A **wine merge tool** cleans up duplicates that still happen (typos, data from before sharing) (§6).
- **No automatic merging, no "merge mode" setting.** Linking and merging are always explicit actions.
- **Two roles:** owner (membership, rename/delete) and member (full CRUD). No Django Group/Permission framework.
- **Departing members don't take shared data with them.** `user` becomes `created_by` (nullable, `SET_NULL`) for attribution only.
- **Order of work:** `VintageNote` split → instance-wide vocab → merge tool → cellar scoping mixin → cellars and links (§12). The first three are useful in a single-user setup too.

---

## 1. Current state

- Stock Django `User`, `django-allauth`, `ENABLE_SIGNUPS=False` by default (`user/signup_adapter.py:8-14`).
- No Group/permission framework. Views filter manually: `.filter(user=request.user)` / `wine__user=...` appears ~26 times in `wine/views.py` and ~20 times in `storage/views.py`.
- Abstract `UserContentModel` (`wine/models.py:19-25`: `user` FK CASCADE nullable, `created`, `modified`) is subclassed by:
  - lookup vocab `Size`, `Grape`, `Region`, `Appellation`, `Vineyard`, `FoodPairing`, `Attribute`, `Source`, each with `UniqueConstraint([..., "user"])`;
  - `Wine` (`UniqueConstraint(["name","wine_type","size","country","user"])` at `:398-404`, and a redundant `user` redeclaration at `:185`);
  - `Vintage` (`UniqueConstraint(["wine","year","user"])` at `:531-536`) with `barcode`, `price`, `drink_by`, `comment`, `tasting_notes`, `ai_tasting_notes`, `rating`;
  - `Storage`, `StorageItem` (`price`, `opened`, `opened_note`, `drink_by` for opened bottles; constraint scoped to `storage`), `StorageItemEvent` (audit log with `note`), `StorageLabel`.
- `WineImage` has its own `user` FK (`SET_NULL`); `user_directory_path` (`wine/utils.py:37-39`) builds upload paths from `instance.user.pk`.
- `StorageItem.vintage` is `CASCADE` (`storage/models.py:128`): deleting a vintage deletes its bottles.
- Prices are formatted with the *owning user's* `UserSettings.currency` (`Vintage.get_price_with_currency`, `wine/models.py:435`). Prices themselves carry no currency.
- `Q(user=None) | Q(user=user)` "global fallback" for lookup vocab is copy-pasted in `wine/forms.py:183-201` and `wine/filters.py:137`.
- Dedup: `_find_matching_wine()` (`wine/views.py:1106`) matches on fields derived from the `"unique wine"` constraint (`_unique_wine_constraint_fields`, `:1091`). Barcode match is separate (`WineScannedView`/`WineScanMultipleView`, `:628,648`). `Vintage.barcode` has no uniqueness constraint.
- Reminders (`wine/tasks.py:118-152`) iterate users with notifications enabled and query that user's vintages/stock.
- `storage/signals.py:9` auto-creates a default `Storage` per new user.

## 2. Proposed data model

```mermaid
erDiagram
    User ||--o{ CellarMembership : "has"
    Cellar ||--|{ CellarMembership : "has members"
    Cellar ||--o{ CellarInvitation : "invites"

    Cellar ||--o{ CellarWine : "lists"
    Wine ||--|{ CellarWine : "listed in"
    Cellar ||--o{ Storage : "owns stock"

    Wine ||--|{ Vintage : "vintages"
    Wine }o--o{ LookupVocab : "grapes, region, ... (instance-wide)"
    Vintage ||--o{ WineImage : "images"
    Vintage ||--o{ VintageNote : "notes"
    User ||--o{ VintageNote : "writes"

    Storage ||--o{ StorageItem : "holds"
    Vintage ||--o{ StorageItem : "bottles of"
    Cellar ||--o{ StorageItemEvent : "history"

    Cellar {
        string name
        string currency
    }
    CellarMembership {
        enum role "owner | member"
        bool notifications
    }
    CellarWine {
        int cellar_id FK
        int wine_id FK
        int added_by_id FK "nullable"
    }
    Wine {
        int created_by_id FK "nullable"
        string name
        enum wine_type
        string country
    }
    Vintage {
        int year
        float abv
        string barcode
        date drink_by
    }
    VintageNote {
        int rating "0-10"
        text comment
        text tasting_notes
    }
    StorageItem {
        int row
        int column
        decimal price
    }
```

New app `wine_cellar/apps/cellar/` (`models.py`/`views.py`/`admin.py`/`forms.py`):

```python
class Cellar(models.Model):
    name = models.CharField(max_length=100)
    currency = models.CharField(choices=settings.CURRENCIES, default="EUR")
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

class CellarMembership(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name="cellar_memberships")
    role = models.CharField(choices=[("owner", "Owner"), ("member", "Member")])
    notifications = models.BooleanField(default=True)
    joined = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("cellar", "user")

class CellarWine(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name="wine_links")
    wine = models.ForeignKey("wine.Wine", on_delete=models.CASCADE, related_name="cellar_links")
    added_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True)
    added = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("cellar", "wine")

class CellarInvitation(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name="invitations")
    email = models.EmailField(blank=True)  # blank for link-only invites
    invited_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True)
    token = models.CharField(max_length=64, unique=True)  # secrets.token_urlsafe
    status = models.CharField(choices=[("pending", "Pending"), ("accepted", "Accepted"),
                                        ("expired", "Expired"), ("revoked", "Revoked")])
    created = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    accepted_by = models.ForeignKey(get_user_model(), on_delete=models.SET_NULL, null=True, related_name="+")
```

`Wine` also gets `cellars = ManyToManyField(Cellar, through=CellarWine)`.

**Scoping per model:**

| Model | Scoped by | Notes |
|---|---|---|
| `Wine` | `CellarWine` links | No `cellar` FK. `user` → `created_by` (nullable, `SET_NULL`); drop the redundant redeclaration at `:185`. |
| `Vintage`, `WineImage` | their `Wine` | `Vintage` constraint becomes `UniqueConstraint(["wine","year"])` — now a real DB guarantee, since a wine is one record. |
| `Storage`, `StorageLabel` | `cellar` FK | |
| `StorageItem` | its `Storage` | Constraint unchanged. |
| `StorageItemEvent` | `cellar` FK | Set from the storage, or from the cellar the action happened in for wine/vintage-level events. |
| Lookup vocab | instance-wide | See below. |
| `VintageNote` | `user` | §7. |

**`UserContentModel`**: replace with two small abstract bases — `TimestampedModel` (`created`, `modified`, `created_by`) for everything, plus an explicit `cellar` FK on the models in the table that have one. A single "scoping key" field no longer fits every model.

**Lookup vocab becomes instance-wide.** The existing `user=None` global rows become the only rows: unique on `Lower("name")` (plus `country`/`region` for `Vineyard`), with `created_by` for attribution. A data migration merges per-user rows with the same lowercased name and re-points their M2M/FK references. Why:

- A wine linked into several cellars can only reference vocab every one of them can use.
- A new shared cellar no longer starts with an empty autosuggest list.
- Merging wines (§6) never needs to remap vocab.
- The only cost is that vocab names are visible to every user on the instance. Grape and region names aren't private. `Source` (shop names) and `Attribute` (custom tags) are mildly personal; moving them to stock or per-user is a deferred follow-up (§13).

**`WineImage` upload path**: key it off the wine (`wines/<wine_id>/...`) instead of `instance.user.pk`. Existing files keep their paths; only new uploads change. This removes the crash for a `NULL` uploader and stops leaking who uploaded what into storage paths.

**Currency moves to `Cellar.currency`**, defaulting to the creator's `UserSettings.currency`. Prices are stock-level (§7), so they're shown in the currency of the storage's cellar, not of whoever entered them.

## 3. Why linked records instead of a catalog per cellar

The first version of this design gave each cellar its own catalog (`Wine.cellar` FK) and handled "I want this wine in cellar B too" by moving or copying. That broke down:

- **Moving** removes the wine from A. **Copying** creates exactly the duplicate that then drifts apart.
- A "shared catalog, personal stock" mode had to point personal stock at wines in a shared cellar. As a result:
  - deleting the shared wine cascaded into a partner's private bottles;
  - leaving the shared cellar stranded your own bottles on a record you could no longer open;
  - wine-level aggregates (bottle count, average price, history) leaked the partner's personal stock.
- Moving a wine also had to remap all of its vocab FKs to the destination cellar's rows.

Linking fixes all of these with one rule set:

```mermaid
flowchart LR
    subgraph Facts["Shared record"]
        W["Wine / Vintage<br/>facts only"]
    end
    subgraph AC["Alice's cellar"]
        SA["Storage: Alice's shelf"] --> IA["StorageItem"]
    end
    subgraph SC["Shared cellar (Alice + Bob)"]
        SK["Storage: Kitchen fridge"] --> IK["StorageItem"]
    end
    subgraph BC["Bob's cellar"]
        SB["Storage: Bob's rack"] --> IB["StorageItem"]
    end
    AC -. CellarWine .-> W
    SC -. CellarWine .-> W
    BC -. CellarWine .-> W
    IA --> W
    IK --> W
    IB --> W
    W --> NA["VintageNote (Alice)"]
    W --> NB["VintageNote (Bob)"]
```

The two sharing modes from the earlier version become configurations of the same primitive:

- **Fully shared cellar:** both members belong to one cellar, which has storages and links.
- **Shared catalog, personal stock:** a shared cellar with no storages; each member keeps bottles in their own cellar. The stock rule (§4) links the wine to each personal cellar automatically.

## 4. Visibility and integrity rules

Let `my_cellars` be the cellars the request user belongs to.

1. **Wine visibility:** `Wine.objects.filter(cellar_links__cellar__in=my_cellars).distinct()`. Vintages and images follow their wine. Anyone who can see a wine can edit its facts.
2. **Stock follows the cellar:** `StorageItem`/`StorageItemEvent` are shown only from `my_cellars`. Every wine-level aggregate (bottle count, `get_average_price_with_currency`, history, "in stock" filter, map, home-page stats) is computed over *those* rows only, never over all of a wine's stock.
3. **Stock implies a link:** creating a `StorageItem` in a storage of cellar C ensures `CellarWine(C, wine)` exists. Unlinking a wine from C while C still holds stock of it is refused, or offered as "remove the N bottles too".
4. **Delete means unlink:** "Delete wine" in a cellar removes that cellar's link (after rule 3). The `Wine` row is hard-deleted only when its last link goes. Nobody can delete a record other cellars still list.
5. **Notes:** you see a `VintageNote` if it's yours, or if its author shares a cellar with you that links this wine. This is derived, so leaving a cellar hides notes both ways with no extra code.
6. **Membership check on every request,** not the active cellar (§9): detail/edit views authorize by rule 1, so a link from a partner works whatever cellar is active.

This should live in one place, e.g. `wine_cellar/apps/cellar/scoping.py` (`visible_wines(user)`, `visible_stock(user)`, `user_cellars(user)`). Views, filters, forms, tasks and the MCP server call it instead of hand-rolling filters.

**Editing shared facts:** an edit changes the record for every cellar that links it. The edit form shows a short "This wine is also listed in other cellars" hint when it is. Field-level history is deferred; `modified` and `created_by` are enough for v1.

## 5. Sharing semantics

**Are known wines merged when people share?** Never automatically. Joining a cellar gives access to what that cellar links; your personal wines stay linked only to your personal cellar. Bringing them over is an explicit "add to cellar" (link) per wine, or in bulk from a selection. Nothing is copied.

**Is access temporary while invited?** No. Accepting an invite creates a normal `CellarMembership`. Access lasts until the member leaves or is removed. Removal is immediate (rules in §4 are evaluated per request).

**Is there a setting?** No merge-mode toggle. The only per-request state is the active cellar (§9), which only picks defaults.

**What does a departing member keep?** Everything linked to their own cellars: their personal cellar's links and stock, their notes. Wines they added to the shared cellar stay there. Since personal stock auto-links (rule 3), any bottle they own stays fully usable.

**Which vocab suggestions show up?** All of them, since vocab is instance-wide (§2).

## 6. Duplicates

**Prevent:**

- `_find_matching_wine` and barcode lookup search `visible_wines(user)`, not one cellar. A match in another of the user's cellars offers **"Add to this cellar"** (create a link) instead of creating a new wine. A match already linked to the active cellar offers "Add vintage/stock".
- `_unique_wine_constraint_fields` derives its fields from the `"unique wine"` constraint, which no longer exists once `Wine` has no scoping FK. Replace it with an explicit `WINE_MATCH_FIELDS = ("name", "wine_type", "size", "country")` tuple.
- Within a cellar, uniqueness becomes an app-level check (form validation via the same matcher), since a DB constraint can't span the M2M. This is an accepted trade-off; `Vintage` keeps a real DB constraint on `(wine, year)`.
- Barcode scans that match vintages in several cellars go to the existing multiple-match page (`wine-scan-multiple`), labeled by cellar.

**Clean up — wine merge tool** (new, also useful for single users):

1. Pick two or more wines and the one to keep. Show conflicting facts side by side; the kept wine's values are the default, with a per-field override.
2. Union M2M fields (grapes, vineyards, food pairings, attributes, sources) and `CellarWine` links.
3. Re-point vintages. Vintages with the same `year` are merged too: re-point `StorageItem`, `WineImage`, `StorageItemEvent`, `VintageNote` (on a `(vintage, user)` clash keep the newer note, append the older comment); facts as in step 1.
4. Delete the merged-away rows. Snapshot fields on `StorageItemEvent` (`wine_name`, `vintage_year`) keep history readable.

Only wines visible to the user can be merged, and the merge requires that the user can see every cellar the involved wines are linked to. Otherwise one member could fold away records that another cellar relies on in ways they can't review.

**On joining a cellar:** an optional "possible duplicates" screen runs the matcher between the joiner's personal wines and the shared cellar's wines and offers merge or link per pair. It is never automatic.

## 7. Separating personal data from the shared record

Once a record can be listed in several cellars, everything on `Wine`/`Vintage` is visible to all of them. Only facts belong there.

| Category | Fields | Goes to |
|---|---|---|
| Facts | `Wine`: name, type, category, grapes, size, country, region, appellation, vineyard, location, food pairings, attributes, source. `Vintage`: year, abv, barcode, `ai_tasting_notes`. `WineImage` | Stay on the shared record |
| Opinion | `Vintage.rating`, `Vintage.comment`, `Vintage.tasting_notes` | `VintageNote` (per user) |
| Purchase | `Vintage.price` | `StorageItem.price` (already exists). Data migration copies `Vintage.price` onto that vintage's stock items without a price, then drops the field. Prices on vintages with no stock are lost — accepted, they're never shown once aggregates are stock-only (§4). |
| Drinking window | `Vintage.drink_by` | Stays on `Vintage` as a shared drinking window. A per-cellar override is deferred. |
| Opened bottle | `StorageItem.opened`, `opened_note`, `drink_by` | Already on stock; cellar-scoped via storage. |
| Consumption log | `StorageItemEvent.note` | Already on the event; cellar-scoped (§2). |

`ai_tasting_notes` is a generated cache, not an opinion, so it stays shared. `Wine.source` and `Wine.attributes` are mildly personal; v1 keeps them on the record (see §13).

```python
class VintageNote(models.Model):
    vintage = models.ForeignKey(Vintage, on_delete=models.CASCADE, related_name="notes")
    user = models.ForeignKey(get_user_model(), on_delete=models.CASCADE, related_name="vintage_notes")
    rating = models.PositiveIntegerField(
        null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(10)]
    )
    comment = models.TextField(blank=True)
    tasting_notes = models.TextField(blank=True)
    created = models.DateTimeField(auto_now_add=True)
    modified = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["vintage", "user"], name="unique vintage note")
        ]
```

- **Scoped to the user**, not the cellar: an opinion belongs to a person; cellar scoping would bring back the single-field conflict.
- **`CASCADE` on user**, not `SET_NULL`: notes are personal text, so deleting an account deletes them. Leaving a cellar only hides them (§4 rule 5).
- **Averages** (`Wine.get_average_rating`) aggregate over notes the viewer can see.

**Places to change:** `WineFilter` and rating sort (annotate the viewer's own note), `Wine.get_average_rating`, `VintageForm` (facts part + "my note" part), AI upload pre-fill (writes a `VintageNote`), serializers, MCP tools, fixtures, tests. Matching and barcode lookup only compare facts and are unaffected.

**Migration:** add `VintageNote`; copy `rating`/`comment`/`tasting_notes` into one note per vintage that has any of them (`user = vintage.user`); drop the three fields.

## 8. Roles and invitations

- **Owner:** rename/delete the cellar, change its currency, invite/remove members, transfer ownership. **Member:** full CRUD on the cellar's links and stock; can leave. No finer-grained permissions in v1.
- **Leaving:** any member can leave. If the last owner leaves, the longest-standing remaining member becomes owner. When the last member leaves, the cellar is deleted (`post_delete` on `CellarMembership`). That deletes its storages, stock and links, and the wines that were only linked there (rule 4). Wines also linked elsewhere survive.
- **A user always has at least one cellar.** The personal cellar can be deleted once another exists.
- **Invites:**
  - The owner creates an invite and gets a **copyable link**. Email is optional, since many self-hosted instances have no working mail setup. The app has no in-app notification system, so the link is the main channel.
  - Existing users open the link while logged in and confirm. New users get a signup that bypasses `ENABLE_SIGNUPS=False` **only** for a valid pending token (`is_open_for_signup` in `user/signup_adapter.py`, both the account and social-login variants).
  - If the invite names an email, the accepting account's verified email must match. Link-only invites accept any account; they are single-use and expire (`expires_at`, default 7 days).
  - Tokens are `secrets.token_urlsafe`, never sequential.
  - The cellar settings page lists pending invites with resend/revoke.

```mermaid
sequenceDiagram
    actor Owner
    participant App
    actor Invitee

    Owner->>App: Create invite (optional email)
    App->>App: CellarInvitation(token, pending, expires_at)
    App-->>Owner: Copyable link (and email, if configured)
    Owner-->>Invitee: Shares link
    Invitee->>App: Open link
    alt Token unknown, expired, revoked or used
        App-->>Invitee: Error
    else Has an account
        App->>App: Log in, check email if invite names one
    else No account (signups closed)
        App->>App: is_open_for_signup allows this token only
        App->>App: Sign up, check email if invite names one
    end
    App->>App: CellarMembership(member), status=accepted
    App-->>Invitee: Optional "possible duplicates" screen (§6)
```

## 9. UX

- **Navbar cellar switcher** sets the active cellar (session var). It only picks **defaults**:
  - where new wines get linked;
  - the default filter of the wine list;
  - the preselected storage when adding stock.
  It is never used for authorization (§4 rule 6). A detail page for a wine not linked to the active cellar opens normally and shows which of your cellars list it.
- **"All my cellars"** is an entry in the switcher: the list, search, map and stats over every cellar the user belongs to. Each wine shows small cellar badges once the user has more than one cellar.
- **Adding a wine:** the form has a cellar selector (default: active; hidden when the user has one cellar). Duplicate matching runs across all visible wines (§6).
- **Adding stock:** the storage picker (`storage_picker_payload`, `storage/views.py:280`) lists storages from all the user's cellars, grouped by cellar. The chosen storage decides the stock's cellar and triggers the auto-link (rule 3). No second switcher is needed.
- **"Add to cellar…" / "Remove from this cellar"** actions on wine detail and as a bulk action on the list.
- **History shows who did it** ("Bob consumed 1 bottle"), using `created_by` on `StorageItemEvent`.
- The cellar switcher stays a flat list; most users will have two cellars.

## 10. Reminders

`drink_by_reminder` and `opened_bottle_reminder` (`wine/tasks.py:118-152`) iterate **cellars** with stock:

- Drink-by: vintages with `drink_by == today + 14` and stock in that cellar.
- Opened bottle: that cellar's opened items due today.
- One email per member with `UserSettings.notifications` **and** `CellarMembership.notifications` enabled.
- A user in several cellars holding the same vintage gets one combined email, not one per cellar: collect per user, then send.

## 11. MCP server

`mcp_server/server.py` has no session, so no active cellar. Every tool scopes through `visible_wines(user)` / `visible_stock(user)` (§4), i.e. all the token owner's cellars, and results include the cellar name(s). Tools that create data take an optional `cellar` argument, defaulting to the user's personal cellar. The existing rule that every tool must filter via `_wines()` stays; `_wines()` just delegates to the scoping module.

## 12. Migration path and order of work

Each step is its own PR:

1. **`VintageNote` split** (§7) and `Vintage.price` → `StorageItem.price`. Independent of cellars.
2. **Instance-wide lookup vocab** (§2): merge per-user rows by lowercased name, re-point references, replace the constraints, and drop the `Q(user=None) | Q(user=...)` code in `forms.py`/`filters.py`.
3. **Wine merge tool** (§6). Useful immediately for single users; required before sharing makes duplicates more visible.
4. **Scoping module + mixin** (`visible_wines`, `visible_stock`, `request.cellar`). At first it still filters by user; it replaces the ~46 ad-hoc call sites in views, `filters.py`, `forms.py`, `tasks.py` and `mcp_server/server.py`, so the switch to cellars later touches one module.
5. **Cellars:**
   1. Add `Cellar`, `CellarMembership`, `CellarWine`, `CellarInvitation`.
   2. Data migration: one `Cellar` + owner membership per user; one `CellarWine` per existing wine (its user's cellar); `cellar_id` on `Storage`, `StorageLabel`, `StorageItemEvent` from their user; `Cellar.currency` from `UserSettings.currency`.
   3. Rename `user` → `created_by` (nullable, `SET_NULL`), drop `Wine`'s user-scoped constraint, change `Vintage`'s to `(wine, year)`, replace `_unique_wine_constraint_fields`.
   4. Switch the scoping module to cellars; extend `storage/signals.py` to create `Cellar` → owner membership → default `Storage` for new users.
   5. `WineImage` upload path, reminders, MCP.
6. **Sharing UI:** switcher, invites, leave/remove, "add to cellar", duplicates-on-join screen.

Run `manage.py makemigrations --dry-run --check` before merging each step.

## 13. Alternatives considered

| Option | Why not (for now) |
|---|---|
| **Catalog per cellar** (`Wine.cellar` FK, move/copy between cellars) | The first version of this doc. Copies drift apart, and personal stock on shared records loses or leaks data (§3). |
| **Copy with provenance** (copy into B with `source_wine`, optional sync) | Sync conflicts are harder than shared editing of facts, and duplicates still exist. |
| **One catalog per instance** (no scoping on facts, global matching) | Simplest code. But it exposes every wine to every user, which is only fine when everyone on the instance trusts each other. It is close to the linked model with "every wine linked everywhere", so it could become an instance setting later without a schema change. |

## 14. Deferred / out of scope for v1

- Per-note privacy flag (notes are visible to co-members per §4 rule 5).
- Per-cellar override of `Vintage.drink_by`.
- Moving `Wine.source` to `StorageItem` ("where *I* bought it") and making `Attribute` per user.
- Field-level edit history on shared records.
- Self-service account deletion (only the intended behavior is specified: notes deleted, `created_by` set to NULL, memberships removed, empty cellars deleted).
- Erasure of shared, multi-contributor facts (only PII via `created_by`).
- Fuzzy duplicate matching (matching stays exact/case-insensitive, as today).

## 15. Implementation notes

Where the code differs from or details the design above:

- **Visibility lives in `wine_cellar/apps/cellar/scoping.py`** (`visible_wines`, `visible_vintages`, `visible_stock`, `visible_storages`, `visible_events`, `visible_notes`). Wine visibility uses an `Exists` subquery over `CellarWine`, not a join, so annotations on wine querysets don't fan out. State-changing operations (link, unlink, leave, delete cellar, accept invitation) are in `cellar/services.py`; merging is `wine/merge.py`.
- **`UserContentModel` became `TimestampedModel`** (`created_by`, `created`, `modified`). Only `Storage` and `StorageItemEvent` carry an explicit `cellar` FK; `StorageItemEvent.cellar` is nullable for legacy rows without an owner.
- **Active cellar defaults to "All my cellars"** (no session value). `ActiveCellarMiddleware` sets `request.cellars` and `request.cellar` (one query per request) and drops a stale session value.
- **"Delete wine" removes it from all of the user's cellars** that list it (or the one passed as `?cellar=`), with their active bottles; the record is deleted when no links remain. Deleting a vintage is refused while active bottles of it sit in a cellar the user isn't a member of.
- **Invitation expiry is by date** (`expires_at`); the status field only has `pending`, `accepted`, `revoked`. The signup bypass uses the invitation token stored in the session when an anonymous visitor opens the link.
- **The cellar selector on the forms is optional** and falls back to the active or personal cellar, so single-cellar users never see it.
- **Duplicate check on create/edit** is case-insensitive on the name and searches all visible wines. A match in another cellar links to a confirmation page that adds it to the target cellar.
- **Average price** is computed in Python per currency from visible stock (`cellar/money.py`); the list's price sort uses the average bottle price of the stock in scope, without currency conversion.
- **MCP**: this branch has no OAuth yet, so `mcp_server/server.py` acts as the user named in `WINE_CELLAR_MCP_USER`; `_wines()` scopes through `visible_wines`. Merge with the OAuth branch by resolving `_current_user()` from the token there.
- **Migrations**: wine `0024`–`0027`, storage `0014`–`0015`, cellar `0001`–`0002`. Data migrations run forward and backward (`tests/cellar/test_migrations.py`, marked `migration`).

