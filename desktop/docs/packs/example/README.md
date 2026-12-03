# Example L1 pack (documentation only)

**This is not an installable pack.** It ships no payload, its `files` entry is a
placeholder and its `id` is in the reserved `org.example.*` namespace. It
exists so the format can be read next to a concrete manifest, and so the
review checklist in `../PACKS.md` has something to point at.

Installing it fails at the hash check, which is the correct outcome for a
document. It would also fail earlier on a 2.3.0 build, because it declares
`app: ">=2.4 <3"` and packs arrive in 2.4.

## What a real pack of this shape looks like

```
org.example.portra-warm-1.0.0.zip
+-- manifest.json          <- ../manifest.json, with real values
+-- files/
    +-- preset.json        <- the payload
```

A preset pack is one JSON document and nothing else. Everything a pack may
contain is listed in `files` with its `sha256` and `size`; the archive may not
contain a file the manifest does not name, and the manifest may not name a file
the archive does not contain.

## The payload this example describes

```json
{
  "schemaVersion": 1,
  "kind": "edit",
  "name": "Warm negative",
  "params": {
    "filmStock": "kodak_portra_400",
    "printStock": "kodak_portra_endura"
  },
  "adjustments": {}
}
```

That is the whole idea: a preset names a built-in stock pair and leaves the
adjustments at their defaults. It carries no image, no crop and no folder --
crops belong to a frame and folders belong to a machine (`PACKS.md` 3.3).

## Reading the manifest

| field | what it does here |
|---|---|
| `schemaVersion: 1` | the only version this build understands; a `2` would be refused as *needs a newer SpektraLab* |
| `id: org.example.portra-warm` | identity and directory name; `org.example.*` must never be published |
| `version: 1.0.0` | semver; a different artefact must never reuse it |
| `kind: preset` | one kind per pack, and this one says what is inside `files/` |
| `app: ">=2.4 <3"` | satisfied by 2.4.0 and up to (not including) 3.0.0 |
| `license: CC-BY-SA-4.0` | what a user may do with the payload |
| `author`, `homepage` | attribution, and where the pack came from |
| `description` | shown in the pack list; says example-only in the text itself |
| `provenance.status: unsourced` | a preset has no measurement to cite, and `source` is the literal `none` |
| `provenance.method` | says *why* there is no source, which is the difference between unsourced and unexplained |
| `files[0]` | the placeholder: 0 bytes, 64 zeroes. A real pack recomputes both |

`provenance.status` may not be `unsourced` for `profile` or `lut`: a pack that
changes pixels has to name a source or say it is an estimate (`PACKS.md` 5.2).

## What would happen after a real install

1. The pack lands in `%AppData%\app.spektralab.desktop\Packs\org.example.portra-warm\1.0.0\`
   and `Packs/index.json` gains an entry whose `active` is `1.0.0`. The index
   write is the only moment anything changes.
2. *Warm negative* appears in the preset list, beside the built-ins, with an
   **Unsourced** badge.
3. Applying it sets `filmStock` and `printStock` to the built-in ids and writes
   `packs.preset = { id, version }` into the frame's sidecar. The frame can be
   reopened on a machine without the pack: the parameters are already in it, so
   the picture does not change -- only the preset's name is missing.
4. Uninstalling removes the preset from the list and leaves every frame that
   used it exactly as it is. There is no cleanup pass over user data, because
   a sidecar is the user's, not the pack's.

## Turning this into a real pack

Copy the directory, then:

- pick an `id` under a namespace you control (`com.yourname.films`),
- write the payload into `files/`,
- set `files[].sha256` and `files[].size` from the actual bytes
  (`Get-FileHash -Algorithm SHA256 <file>`, lowercase, 64 characters),
- replace `provenance` with the real source or with a named estimate,
- and bump `version` for every change after the first publish.

The schema next door (`../manifest.schema.json`) can validate the result
without the app; `../PACKS.md` section 7.3 lists the checks that need the app
because a schema cannot express them.

