---
title: Upload links
summary: How an admin's service call opens a link that stores 1 document with no login.
implements:
  - custom_components/home_keeper/upload_links.py
related: [documents-photos, appliances, events-api, architecture]
source_hash: c41bc1f83cf4
---

# Upload links

An AI agent or a script can add a document with a service call and 1 HTTP request. The call to
`home_keeper.sign_document_upload_url` opens a link, and a `PUT` of the document to that link
stores it. It is the counterpart of `sign_document_url`, which gives a link to download.

## Goals

- **G1. An admin decides each upload.** Only an admin opens a link, and the link holds the
  appliance, the part and the file name. The sender of the document chooses only its bytes.
- **G2. A link is worth little to a thief.** It works 1 time, for a short time, for 1
  document. A reply holds no data of the home except ids.
- **G3. 1 set of upload rules.** An upload through a link and an upload in the panel run the
  same code for the type, the size, the path and the count.
- **G4. A link stays secret.** Home Keeper writes no link to a log, an event, diagnostics or
  the disk.

## Non-goals

- A link that replaces or deletes a document. `remove_part_file` and `remove_asset_document`
  do that, with the rights of the caller.
- A link for a task photo or for an import.
- Bytes inside a service call ([documents-photos](documents-photos.md#non-goals)).

## Design

### The open links

`upload_links.UploadLinks` maps the SHA-256 hash of a token to its expiry and its
`upload_links.UploadTarget`. The token has 256 random bits from `secrets`. The object is in
`hass.data`, so a link works after an entry reload, and a restart closes all links. The module
imports no Home Assistant code and gets the time from the caller (`time.monotonic`), so a change
of the system clock does not keep a link open.

`upload_links.UploadLinks.take` removes the link before the caller reads the body, with no
`await` between the lookup and the removal. So 2 requests at the same time cannot use 1 link, and
a failed upload also uses it. At most `MAX_OPEN_LINKS` (10) are open, each for `LINK_LIFETIME_S`
(10 minutes).

### The service

`sign_document_upload_url` is admin-only. It refuses an unknown appliance or part, a part that
has a file, a full appliance and an empty file name, before it opens a link. The pure
`assets.upload_refusal` holds these rules, for the service, the route and the panel views. The reply has `url` and `expires_in`,
as the reply of `sign_document_url`, and also `method` and `max_bytes`.

### The route

`HomeKeeperUploadLinkView` takes a `PUT` to `/api/home_keeper/document_upload?token=…` with the
document as the raw body. The steps:

1. Take the link. A used, an expired and a wrong link get the same 404. So does the link of a
   user who is no longer an active admin.
2. Ask `assets.upload_refusal` again, and refuse a compressed body, before the body is read.
3. Stream the body to a temp file with `manuals._stream_to_temp`. An upload of more than 1 hour
   stops.
4. Check again that the user is an admin. Compare the SHA-256 checksum, if the service call
   gave one.
5. Store it with `manuals._attach_document` or `manuals._attach_part_file`, which the panel views
   also use. This step is a task of its own, so a client that hangs up cannot leave a file with
   no record.

`manuals._attach_part_file` holds `manuals.part_file_lock` for the check, the move and the
record, so 2 uploads to 1 part cannot both find it empty. An import and
`store.remove_part_file` hold it too. An import skips a part that got a file after its plan, and
puts no more files in place after a reload of the entry.

The event `home_keeper_asset_updated` names the admin who opened the link, and its parent is the
context of the service call. The reply has the id, the type and the size of the new document, and
no other data of the appliance.

### Where a token can show

The token is in the query, because Home Assistant writes the path of each request to its debug
log. The view returns its errors and never raises `HTTPUnauthorized`, because Home Assistant logs
the full URL of a failed login. The state holds only the hash of the token.

3 logs are outside the control of Home Keeper, and the link in them can still be open:

- Home Assistant logs the full URL of a request that its security filter stops, such as a URL
  with a line end after the token. The HTTP server logs a request line that it cannot parse.
- With debug logging on, Home Assistant logs each websocket reply, also the one with the link.
- A reverse proxy can log the URL of each request. After a `PUT`, the link is used.

## Trade-offs

- **A token of our own** over **the signature of Home Assistant**: Home Assistant checks a
  signed path only on `GET` and `HEAD`, and a signature works many times.
- **Memory** over **storage**: nothing to migrate or clean, and no link on the disk. The cost: a
  restart closes the open links, and the caller makes a new one.
- **A failed upload uses the link** over **a second try**: a thief gets no more tries than the
  owner. The cost is 1 more service call.
- **Only `PUT`** over **`PUT` and `GET` for a check**: a chat app that loads a preview of a link
  does not use it.

## One-way doors

- The service `sign_document_upload_url`: the fields `asset_id`, `part_id`, `filename` and
  `sha256`, and the reply keys `url`, `expires_in`, `method` and `max_bytes`.
- A `PUT` with the raw document as the body, and the reply keys `document_id` or `part_id`,
  `content_type` and `size`. A caller uses `url` as it is, so the route itself can change.
