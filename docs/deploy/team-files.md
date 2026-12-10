# Personalized static files for finals

This feature targets CTFd 3.8.8 in team mode on the platform VM. Each new **Team Personalized Static** challenge has one CTFd ID. Its active release contains private ZIPs with a different expected flag in each variant. The challenge generator supplies verified player ZIPs. The platform verifies package integrity and handles delivery and scoring. The instancer continues to handle live programmes.

## Install on staging

1. Take a consistent backup of MariaDB, the platform `data` volume and the deployment secrets. Keep the working V2 image locally.
2. Check out `codex/finals-team-files` and keep the same Compose project name, deployment secrets, volumes and VM-specific settings when upgrading. Build and replace the application with the Compose files used on this platform. For the connected two-VM deployment use `docker compose -f compose.yaml -f compose.finals-plugins.yaml up -d --build --wait`. Migrations add six plugin tables. Existing teams and challenges keep their IDs.
3. Open **Admin Panel → Plugins → Dynamic Challenge Manager**, or visit `/admin/dynamic-challenges`. Create or import the real teams and their player accounts in CTFd using the existing organizer workflow.

## Use a random pool

Choose a Team Personalized Static challenge and upload its organizer ZIP. Skip team mapping. Set the manifest field `"assignment": "random"` and use `"slot": "S001"` in each variant instead of team_code and ctfd_team_id. Include size, sha256, verified, flag and the matching path, for example `files/S001.zip`. Slots are unique 1–6 character uppercase letters, digits, underscores or hyphens. Include 1–110 ZIPs and at least one per registered eligible team.

Publishing assigns one random file per registered non-banned CTFd team. Remaining files stay private until a new team downloads for the first time. Multiple members of a team share its assignment. Renaming a team preserves the assignment. If the pool runs out, the new team gets an availability error and the existing assignments stay in place. The batch report lists each slot and its numeric CTFd team ID; spare slots have a null team ID.

## Fixed assignments with a roster

Export the organizer workbook as UTF-8 CSV with its original `Team Name` and `Team ID` headers. Upload it under **Team mapping**. The preview shows each supplied code, the exact registered name and CTFd's assigned integer ID. Resolve missing, duplicate or mismatched names before confirming. A repeat import of the same bindings is safe. A subsequent team rename keeps its existing binding. A conflicting rebind is refused. Keep the real roster private.

Download **generator team IDs**. The CSV contains `team_code,ctfd_team_id`. Give this to the challenge creator. Use these IDs for this database and release. Another deployment can have different IDs. The generator needs no database credentials.

## Prepare and publish

Create a fresh challenge of type **Team Personalized Static** for each finals challenge. Use its numeric CTFd ID in the manifest. In Release control assign it to a channel and programme using `static_per_participant`. Use **Dynamic Challenge Manager** for the files. Uploading the team archives through CTFd's ordinary Files tab would share them as ordinary attachments.

One organizer ZIP represents one challenge version. It contains `manifest.json` and `files/LTF001.zip` through `files/LTF101.zip`. Every inner ZIP contains only that team's playable content. The example below shows a single entry. Include one entry per confirmed team in a fixed-assignment package. Replace the sample integer, size, digest and flag with the generator's outputs.

```json
{
  "version": 1,
  "challenge_id": 42,
  "release": "finals-r2-v1",
  "variants": [
    {
      "team_code": "LTF001",
      "ctfd_team_id": 218,
      "path": "files/LTF001.zip",
      "size": 12345,
      "sha256": "replace-with-the-64-character-sha256-of-the-inner-zip",
      "verified": true,
      "flag": "L3m0n{...}"
    }
  ]
}
```

The creator must independently verify the intended solution for each variant before marking it verified. This plugin checks all 101 assignments, archive boundaries, CRCs, SHA-256 hashes, sizes, and distinct file and flag values. It does not run generator code or solve the challenge. The organizer manifest contains answer keys. Transfer it privately and keep it out of Git, public attachments, backups accessible by participants, and web directories. Only a keyed digest of each expected flag is stored in MariaDB. Retain the application secret key across restarts and restores.

Select the challenge and upload the package. **Validate and stage** leaves the current version active. **Publish this version** rechecks all file hashes and assignments and switches the active version in one database transaction. Release the programme and its channel when ready. Each signed-in team can then select **Download My Challenge**. CTFd records normal attempts, solves and points. Wrong-team matches are visible under **Flag reuse alerts**. Organizers can review and export individual incidents.

## Storage and rollback

The standalone `data` volume stores packages under `/data/personalized`, outside the web uploads directory. Each team ZIP can be up to 64 MiB. Each organizer package is limited to 512 MiB of unpacked content, with a default 8 GiB private store quota. Adjust `LTF_STORAGE_QUOTA_MIB` in the CTFd service environment if required. Configure the reverse proxy's upload limit and timeout for your package size. An interrupted import can leave an unused private folder. Reconcile folders against `ltf_batch.directory` before reclaiming space.

To roll back a batch, publish the preceding verified version again. To stop delivery, withdraw the active version. These actions retain solve history. To leave the feature disabled, withdraw its batches and withhold its programmes. For an application downgrade to V2 after creating personalized challenges, restore the matching pre-upgrade MariaDB and platform data backup together with the V2 image. V2 cannot read the new CTFd challenge type. A full backup restore also rolls back later event activity.

## Repeat the checks

Use disposable local deployments. The scripts create synthetic users, challenges and scores. For a baseline run of the existing challenge flow, use `python tools/quickstart_check.py` with the rehearsal platform's URL and organizer password. For the complete roster run:

```sh
python tools/finals_team_files_check.py --url http://127.0.0.1:18144
```

By default the test uses the exact 101 codes with synthetic team names. To rehearse privately with the actual names, add `--roster-csv /path/to/teams.csv`. It creates teams in reverse order, confirms the CSV mapping through the admin page, stages three separately verified demo challenges, and uses 101 signed-in browsers. It compares each download with the expected bytes, submits another team's flag, submits the team's own flag, retries a solve, checks the scoreboard and exercises version withdrawal and rollback.

Use a second empty rehearsal database with the challenge-host overlay, agent, router, and demo-web fixture for the live check:

```sh
python tools/finals_instance_check.py --url http://127.0.0.1:18146 --router http://127.0.0.1:18143
```

## Local rehearsal results

On 10 December 2026, the source-built x86-64 image ran with CTFd 3.8.8, MariaDB, Redis and four web workers. In a disposable database the organizer confirmed the 101 actual roster names and codes and exported their numeric IDs. Three demo challenges passed the complete roster test with up to 32 HTTP clients active at a time.

| Check | Observed result |
| --- | --- |
| Private downloads | All 303 downloaded ZIPs matched the expected SHA-256 and contained the matching team code and test answer. |
| Flag checks | 303 own flags accepted, 303 wrong-team flags rejected and recorded for review, 303 duplicate solves awarded no additional points. |
| Scoreboard | Every team earned 150 challenge points and the existing 100-point channel bonus. |
| Release operations | Verified replacement, rollback, withdrawal, restoration and rejection of an incomplete manifest. A separate restart check preserved the mapping and file. |
| Existing challenges | The original pre-upgrade test solve and challenge value survived. Eight teams played the existing standard and dynamic-value types with zero errors across 56 measured requests. |
| Live instances | Two teams started separate HTTP demo containers. Repeated starts returned the same address, each team's flag scored only for its owner, and stopping removed both routes. |

The challenge fixtures were local test content. Campus routing, TCP instances, real finals archives and native ARM64 deployment were outside this rehearsal.
