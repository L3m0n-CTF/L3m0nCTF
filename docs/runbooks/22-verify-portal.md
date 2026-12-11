# 22. The participant verification portal (verify.l3m0nctf.xyz)

Every person who took part in L3m0n CTF 2026 gets one code, printed on their certificate with a QR code. Anyone (an employer, a college) can type
the code at **https://verify.l3m0nctf.xyz** or scan the QR code and see who the certificate was issued to.

| Code | Who | Shown on the page |
|---|---|---|
| `L3M0N26-ORG-xxxxx` | an organiser (the crew's list of names) | Event Name "L3m0n CTF 2026", Role "Organizer", Name, Issue Date |
| `L3M0N26-PAR-xxxxx` | a member of a studio that scored **above 0 TRP** in the online qualifiers | Event Name "L3m0n CTF 2026 Qualifiers", Role "Participant", Username, Studio Name, Issue Date |
| `L3M0N26-ACH-xxxxx` | a member of a **top-3** studio of the finals | Event Name "L3m0n CTF 2026 Finals", Role "Winner", Username, Studio Name, Studio Rank (1st-3rd), Issue Date |
| `L3M0N26-APP-xxxxx` | a member of any other finals studio | Event Name "L3m0n CTF 2026 Finals", Role "Participant", Username, Studio Name, Studio Rank (4th and up), Issue Date |

The five characters of every code the tool makes come from 21 consonants (no vowels: no I/O to mistake for 1/0, no accidental words); they are
unique across all categories. **Organiser codes are the exception:** the organisers' codes were handed out before this tool existed and are
permanent, so an ORG code may hold any five capital letters or digits (section 2). PAR, ACH and APP codes are never written by hand: the tool
draws them when the codes are issued, after the qualifiers (section 3) and after the finals (section 4).
**One code per person:** a qualifier who reaches the finals ends with the finals code only (the qualifier code's page then says "replaced" and links to
the new one). How codes reach people: qualifiers see theirs on the platform's studio page (step 7 below: loaded with one command, released by any crew account);
finalists get printed certificates.

## How it works (and why it can run for years)

The portal is a **static website**. `python -m l3mon verify build` turns the private credentials database into one ready-made page per code; nginx
serves the files read-only (`deploy/nginx/verify/verify.conf`, overlay `verify`). There is no application, no login and nothing that writes on the
server, the pages carry a strict Content-Security-Policy, and the same folder can later be served by any static host (a tiny VM, or a Cloudflare
Worker like the landing page) without changing a line. A withdrawn code's page names nobody.

Files: `tools/l3mon/verify/` (codes, database, issue rules, QR encoder, site builder, `export_prelims.py`), `tools/ops/verify-publish.sh`,
`deploy/nginx/verify/verify.conf`, `deploy/nginx/snippets/verify-headers.conf`, `deploy/compose/compose.verify.yml`; tests `tools/tests/test_verify_*.py`.

## PRIVATE data: never in this repository

- the **credentials database** (`credentials.sqlite`): the only record of the codes. Keep it on the owner's laptop **and** a backup copy (it cannot
  be re-made: codes are random). It holds real organiser names, usernames and studio names.
- the **organiser list** (one full name per line), the **prelims export**, the **finals results**, the **sponsor folder** (`sponsors.json` and logos).

Suggested place on the laptop: a folder outside every repository, e.g. `D:\l3m0nCTF\private-verify\` (and its backup).

**The Issue Dates (the organisers' decision of 27 Nov 2026):** organisers (ORG) **2026-12-12**, finals winners (ACH) and finals participants (APP)
**2026-12-12**, qualifier participants (PAR) **2026-11-28**. Every `--date` below uses them. The organisers' codes were issued with their date on
27 Nov 2026; a code keeps the date it was issued with, whatever a later run says.

## 1. Make the database (once)

```bash
cd tools
python -m l3mon verify init D:/l3m0nCTF/private-verify/credentials.sqlite     # makes the folder too if it is not there
```

Names may hold any character; the tool writes UTF-8 when its output goes to a file or a pipe, so `verify list > list.txt` is safe.

## 2. Organisers

```bash
python -m l3mon verify issue D:/l3m0nCTF/private-verify/credentials.sqlite --date 2026-12-12 --org D:/path/to/org.txt
```

Re-running with a longer list issues codes only to the new names; a removed name is reported, never deleted (use `withdraw`).

**Permanent organiser codes.** A line may end in the organiser's own code, after a tab or spaces: `Full Name<TAB>L3M0N26-ORG-XXXXX`. That code is
stored exactly as written (any five capital letters or digits) and never changes; a line with only a name gets a code drawn by the tool. Load the
organisers **before** the qualifier codes are issued, so that no drawn code can take a permanent code's five characters (the run would stop and
name it). The run stops, and writes nothing, when the same code is on two lines, when a code is already held by someone else, or when a person
already holds a different code (a code is permanent: withdraw the old one first if the list is right). Mind the look-alikes in these codes
(`O` and `0`, `I` and `1`): the page matches the code exactly, so print them in a font that tells them apart.

## 3. Qualifier participants (after the qualifiers end, 28 Nov 22:00 IST, and after any Revoke/Restore)

The export runs **read-only** inside the platform container on the VM (**ask the owner first**, rule R3):

```bash
# on the laptop: copy the export script up
# (the gcloud configuration and project as in the owner's private notes, with CLOUDSDK_CORE_PROJECT set as for tools/ops/gate.sh)
gcloud compute scp tools/l3mon/verify/export_prelims.py <platform VM>:/tmp/export_prelims.py --zone=<zone> --tunnel-through-iap --quiet
# on the VM
cd ~/L3m0nCTF && set -a && . /etc/l3mon/production.env && set +a
docker exec -i "$(tools/compose.sh ps -q ctfd)" bash -c "source /usr/local/lib/l3mon-env.sh; python -" < /tmp/export_prelims.py > /tmp/prelims-export.txt
# back on the laptop: fetch it, then DELETE both copies on the VM (rm /tmp/prelims-export.txt /tmp/export_prelims.py)
```

It lists every member of every studio the public scoreboard ranks (above 0 TRP; hidden and banned studios, banned or hidden accounts and crew
accounts are left out), between two marker lines. Then:

```bash
python -m l3mon verify issue D:/l3m0nCTF/private-verify/credentials.sqlite --date 2026-11-28 --prelims D:/path/to/prelims-export.txt
python -m l3mon verify list  D:/l3m0nCTF/private-verify/credentials.sqlite     # look before publishing
```

## 4. Finals (after 12 Dec)

The finals system's export format is **not decided yet**. Until it is, the tool reads a CSV with `username,studio,rank` and optionally `user_id`
(the platform's user id, which matches a qualifier exactly; without it the username is matched, ignoring case):

```bash
python -m l3mon verify issue D:/l3m0nCTF/private-verify/credentials.sqlite --date 2026-12-12 --finals D:/path/to/finals.csv
```

Ranks 1-5 become ACH (Winner: the members of the five winning studios, so up to four certificates per place), 6 and up APP; two studios cannot share a rank. The holders' qualifier codes are marked replaced in the same run.

**A database made before 10 Dec 2026** (winners were ranks 1-3, schema 2) refuses to open until it is brought up to date once: `python -m l3mon verify upgrade DB`. It checks that the table is exactly the old one, copies every record across unchanged, and keeps the old file next to it as `DB.schema2.bak`. It stops, changing nothing, if a finalist (APP) code sits in the fourth or fifth place: withdraw it and run `issue --finals ... --reissue CODE` so its holder gets a winner's code.

**Who is who.** A player is recognised by either the platform user id or the username (Unicode-normalised, spaces and case ignored). When the
two point at two different people already in the database, the run stops and changes nothing: fix the input and run again.

## 5. Build and look

```bash
python -m l3mon verify build D:/l3m0nCTF/private-verify/credentials.sqlite D:/l3m0nCTF/private-verify/site --sponsors D:/l3m0nCTF/private-verify/sponsors
```

Pack it **in PowerShell** (Windows' own tar; Git Bash's GNU tar reads `D:/...` as a remote machine called "D"):

```powershell
tar -czf D:\l3m0nCTF\private-verify\verify-site.tgz -C D:\l3m0nCTF\private-verify\site .
```

`sponsors.json` is `[{"name": "CyberDefenders", "file": "cyberdefenders.png"}, ...]` in the order of the crawl; logos are PNG, SVG, WebP or JPEG
(300 KB at most; an SVG must be a plain drawing). The build refuses anything else and says why.

## 5b. PDF certificates (the qualifiers' downloadable certificate)

With `--certificate`, the build also prints one PDF certificate per valid code of a category, filled in from the database: the holder's username,
the studio, the code, the Issue Date and a QR code back to the code's page. The page then has a **Download PDF** button, and the file is at
`https://verify.l3m0nctf.xyz/<CODE>/certificate.pdf`. Only valid codes get one: a withdrawn or replaced code has no PDF (404).

```bash
python -m l3mon verify build D:/l3m0nCTF/private-verify/credentials.sqlite D:/l3m0nCTF/private-verify/site --sponsors D:/l3m0nCTF/private-verify/sponsors --certificate PAR
```

`--certificate PAR` alone uses the design that ships with the tool (`tools/l3mon/verify/certificates/participant.svg`). For the organisers' own
design: `--certificate PAR=D:/l3m0nCTF/private-verify/certificate-par.svg`. The same option works for ORG, ACH and APP with a design of their own.

**Needs Chrome, Chromium or Edge on the machine that builds** (it prints the PDFs headless, with the network cut off; one that is not found by
itself is named with `L3MON_CHROME=<path>`). About half a second per certificate, four at a time. A rebuild prints only the certificates whose
design or details changed; the others are reused. The same input gives the same bytes.

**Changing the design** (the organisers decide it; nothing in the code changes):

1. Make it in Figma, Inkscape or Illustrator at the paper size (A4 landscape: 297 x 210 mm; in Figma a 1123 x 794 frame).
2. Where a value goes, type its placeholder as text: `{{USERNAME}}`, `{{STUDIO}}`, `{{CODE}}`, `{{DATE}}` (28 November 2026), and if wanted
   `{{EVENT}}`, `{{ROLE}}`, `{{RANK}}`, `{{NAME}}` (an organiser's full name, else the username), `{{URL}}`. `{{CODE}}` and the holder are required.
3. Draw a rectangle where the QR code goes and name it **`qr`** (its fill does not matter; the QR code replaces it). The code fills the whole
   rectangle, including its own quiet margin, so make it the size of the white square the code should sit in. The code is navy on cream unless
   the rectangle says otherwise: add the attributes `data-dark="#000000" data-light="#ffffff"` (six-digit hex colours, nothing else is accepted) for black on white.
   A Canva design wraps every logo in a luminosity mask; some PDF viewers (Windows' own renderer) draw those as black boxes, so fold each mask into
   its picture as a transparent channel before building (the qualifiers' design was prepared that way).
4. **Alignment** of a value of another length: SVG's own `text-anchor` is followed. Figma fixes positions instead, so name the text layer with
   **center** (or centre, middle) to keep it centred, or **right** to keep its right edge; otherwise it keeps its left edge. A long value shrinks to
   fit the page (or the layer's `data-max-width`, in the design's units, when it has one).
5. Export as **SVG with "Outline text" OFF** (outlined text has no placeholders left; the build says so). Fonts: either common system fonts, or
   embedded in the SVG as a `data:` address; pictures (a background exported from Canva, a logo) also only as `data:` (Figma's "embed" export
   does that). The build refuses scripts and anything loaded from the network, and names the reason.
6. Build with `--certificate PAR=<the file>` and **open two or three PDFs** (a short and a long username) before publishing.

Keep the design file with the private files (it is not personal data, but it belongs with the database and the sponsor folder).

## 6. Publish (the VM: ask the owner first)

Once only, first: **deploy a release that contains the portal** (the usual release procedure, with its backup and fingerprint). The overlay file,
the nginx block, the `verify` rate-limit zone, the include in the production template and `tools/ops/verify-publish.sh` all arrive with it; on an
older checkout `tools/compose.sh` stops with "there is no overlay 'verify'".

**The first time, in this order** (publishing BEFORE nginx gets the block means nginx never serves an empty folder):

1. From the laptop, copy the archive up (same gcloud configuration as in step 3):
   `gcloud compute scp D:\l3m0nCTF\private-verify\verify-site.tgz <platform VM>:/tmp/verify-site.tgz --zone=<zone> --tunnel-through-iap --quiet`
2. On the VM, make the folder and publish into it:
   ```bash
   sudo mkdir -p /etc/l3mon/verify/site && sudo chown "$USER" /etc/l3mon/verify/site
   cd ~/L3m0nCTF && bash tools/ops/verify-publish.sh /tmp/verify-site.tgz /etc/l3mon/verify/site && rm /tmp/verify-site.tgz
   ```
3. In `/etc/l3mon/production.env` (with `sudo`): add `,verify` to the `L3MON_OVERLAYS` line, and add the line `L3MON_VERIFY_SITE_DIR=/etc/l3mon/verify/site`.
4. Check, then give nginx the block (nginx is recreated; a few seconds):
   ```bash
   set -a; . /etc/l3mon/production.env; set +a
   (cd tools && python3 -m l3mon deploy check)          # the line "verification portal" must be OK, with the number of certificates built
   tools/compose.sh up -d --wait nginx
   ```

**Every later publish:** step 1, then on the VM `cd ~/L3m0nCTF && bash tools/ops/verify-publish.sh /tmp/verify-site.tgz && rm /tmp/verify-site.tgz`
(the folder comes from `L3MON_VERIFY_SITE_DIR`). No restart: the script copies the files into the served folder.

**Cloudflare (the owner):** a DNS record `verify` -> the platform VM's address (the same address as `play`), **proxied** (orange cloud). An explicit
record wins over the instancer's wildcard `*`. The nginx block answers only the exact name `verify.l3m0nctf.xyz` (Cloudflare's
origin-pull certificate is shared by all its customers, so a looser name would serve the portal under anybody's zone); another domain means
editing its one `server_name` line. The origin certificate already covers `*.l3m0nctf.xyz`, and Authenticated Origin Pulls applies to the
whole zone. **Access:** the portal must stay public. If the crew Access application ever carries the wildcard `*.l3m0nctf.xyz` (the strict instancer
set-up, docs/deploy/instancer.md), add a **Bypass** application for `verify.l3m0nctf.xyz`, exactly as for `play`: the most specific hostname wins.
Optional: a Cloudflare rate-limit rule for `verify.l3m0nctf.xyz` (nginx already allows 60 requests a minute per address).

## 7. The qualifiers' certificates on the platform (after step 6)

Each qualifier participant sees a **"Your certificate"** card at the top of their own studio page (`/team`): their code, a QR code of the
certificate's address and an "Open your certificate" button. Nobody sees anybody else's code. Nothing shows until a crew account releases
the certificates, and every player then gets **one** notification, "Certificates are ready" (a short pop-up and the bell, never the
blocking announcement). Plugin: `plugins/l3mon_certificates`.

1. On the laptop, write the platform's list (the VALID qualifier codes, by platform player id; it is PRIVATE: usernames and codes):
   ```bash
   python -m l3mon verify export-platform D:/l3m0nCTF/private-verify/credentials.sqlite D:/l3m0nCTF/private-verify/certificates.json
   ```
2. Copy it up (same gcloud configuration as in step 3) and look first: without `--apply` nothing is written, it only says what would change
   (how many new, changed, removed; player ids with no account; players who renamed themselves, who keep their code):
   ```bash
   gcloud compute scp D:\l3m0nCTF\private-verify\certificates.json <platform VM>:/tmp/certificates.json --zone=<zone> --tunnel-through-iap --quiet
   # on the VM
   cd ~/L3m0nCTF && set -a && . /etc/l3mon/production.env && set +a
   docker exec -i "$(tools/compose.sh ps -q ctfd)" bash -c "source /usr/local/lib/l3mon-env.sh; cd /opt/CTFd; python -m CTFd.plugins.l3mon_certificates.loader" < /tmp/certificates.json
   ```
3. If it is right, the same command with `loader --apply`, then **delete the copy**: `rm /tmp/certificates.json`. The platform's table is
   now exactly the list (one line in the audit trail, `certificates.import`). Importing releases nothing.
4. Release: crew host, **Admin -> Certificates** (`/admin/l3mon/certificates`): **Release now**, or a day and time (IST) and **Release at
   this time**. Any crew account can; every change is in the audit trail (`certificates.release`, with who did it). **Hide them** takes the
   card off every studio page at once; the codes stay valid on the portal. The notification is sent once only, ever: releasing again after
   hiding sends none.
5. Check: sign in as a test player that has a code and open `/team`: the card shows that player's code, the QR code opens the portal's page.

After a later `issue`, `withdraw` or the finals run, repeat 1-3: a withdrawn code, or a qualifier code replaced by a finals code, leaves the
platform at the next import (the finalist then has no card: their certificate is printed).

**Things to know (the independent review of 27 Nov 2026):**
- **A player who is in no studio sees no card.** The card is on the studio page, and `/team` sends a player without a studio to the join page.
  A qualifier who left or was removed from their studio still gets the notification, but has nowhere to see the code: give it to them by
  hand from `verify list`, or they can find it on the portal only through the code itself.
- **Import only into the platform the qualifiers ran on.** The list is matched by player id. On a rebuilt or restored database a player id
  could belong to a different person, who would then see somebody else's code. In the dry run, a large "renamed since the export" count is
  the warning sign: stop and ask.
- **A release set for later sends its notification only when codes are loaded.** If the table is empty at that moment, nothing is sent and
  the one notification is kept for when codes are imported. A notification that keeps failing is retried by each worker at most every 30 s.
- The import names no code or username in any error: a database error shows only its kind (for example `IntegrityError`).
- **The card's QR code is a picture of its own** (`/api/v1/l3mon/certificate/qr.svg`): it answers only the signed-in player's own code, only
  while released (404 otherwise, never somebody else's), and is never cached. Drawn inside the page it put the studio page over its size
  budget. A future Content-Security-Policy on the platform needs `img-src 'self'` for it (no `data:` images are needed).

## Check that it works

```bash
curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" https://verify.l3m0nctf.xyz/   # 200 and no redirect (a redirect to cloudflareaccess.com means Access caught it)
curl -s -o /dev/null -w "%{http_code}\n" https://verify.l3m0nctf.xyz/L3M0N26-PAR-BBBBB  # 404 (no such code)
curl -s -D - -o /dev/null https://verify.l3m0nctf.xyz/<a real code> | grep -i "content-security-policy\|x-robots-tag"
```

With PDF certificates: `curl -s -o /dev/null -w "%{http_code} %{content_type}\n" https://verify.l3m0nctf.xyz/<a real PAR code>/certificate.pdf`
gives `200 application/pdf`.

Then open a real code in a browser and scan its QR code with a phone.

## Withdraw a code

```bash
python -m l3mon verify withdraw D:/l3m0nCTF/private-verify/credentials.sqlite L3M0N26-PAR-XXXXX --reason "why (kept private)"
```

Then build and publish again. The page then says the certificate was withdrawn, without any name. A routine re-run never gives that person a new
code. To correct a certificate (a wrong rank, a misspelt name), withdraw the old code and run `issue` with the corrected list and
`--reissue <old code>`: only then is a new code issued to that person.

## Correcting a certificate on the platform (`cert-admin`)

After the qualifiers a person (for example the faculty coordinator) must be able to correct a published certificate (a name written another way, a
corrected PDF, a withdrawal) **without the owner's laptop**. The certificate is made on that person's own computer (any PDF editor, or the same
design); the platform only stores it. Nothing is printed on the server, so it needs no browser.

**What lives where.** The names are in the credentials database (`credentials.sqlite`) and in the static files nginx serves
(`/etc/l3mon/verify/site/c/<CODE>.html` and `.pdf`). The platform's own database has only "player id -> code" and no names, so it is not touched
when a name changes. From the day this is set up the copy **on the VM** (`/etc/l3mon/verify/private/credentials.sqlite`) is the master; the laptop
copy is an archive. Bring the master back whenever the teammate or the owner needs it (see "Taking the master home").

**The commands** (run on the VM as one of the people allowed to; no sudo):

```bash
cert-admin find "text"                                      # a username, a studio or a code
cert-admin rename L3M0N26-PAR-XXXXX "Real Name" --pdf ~/new.pdf --dry-run     # look first
cert-admin rename L3M0N26-PAR-XXXXX "Real Name" --pdf ~/new.pdf               # asks "Type yes to do it"
cert-admin put-pdf L3M0N26-PAR-XXXXX --pdf ~/new.pdf                          # only the PDF
cert-admin withdraw L3M0N26-PAR-XXXXX "why (kept private)"
cert-admin edit L3M0N26-ACH-XXXXX --name "N" --studio "S" --pdf ~/new.pdf     # a winner's name and/or studio (see "The finals certificates")
cert-admin edit-many --rows ~/real.json --pdf-dir ~/real                       # the real names of the whole list at once
cert-admin status                                           # what is on the platform and what was done last
cert-admin selftest                                         # after the set-up and after any update of the tools; changes nothing
```

`rename` keeps the **code and its QR**, so a certificate that was already handed out stays valid and its page shows the new name. The page still
labels the field "Username" (the record holds one name for a participant). A name is 1 to 60 characters, no braces, tabs or line breaks.

**What it checks, and refuses before it writes anything:** the code must be a valid, published participant code (not an organiser's, not a held-back
one, not withdrawn); the PDF must be a plain one-page PDF of at most 5 MB (no scripts, launch actions, attachments or encryption); nobody else is
running a correction (a lock file); the design on the server is the one the live site was made with (otherwise every other certificate would have to be
printed again). Then it builds the whole site twice with the same tools, from copies of the record as it is and as it will be, and refuses unless
the only difference is this code's page and PDF; the corrected page must find every style and logo it points to on the live site. **The real database is
changed only after that**, once the new files are built and written beside the live ones (after a backup of the database, `.../private/backups/`);
then the files are swapped in, one rename each, and `build.json` is updated for exactly those files. So a failure, or a kill, before the swap leaves the
database and the site exactly as they were. If it is stopped DURING the swap it says `HALF UPDATED`: **run the same command again**, every step can be
repeated. It uses about 60 MB of memory (the builder streams the PDFs instead of loading them) and asks the kernel to stop it before anything else if the
machine ever runs out of memory. Every change is logged (`/etc/l3mon/verify/private/cert-admin.log`: who, when, the old and the new name, the PDF's
fingerprint).

**To undo a change:** run the command again with the old name and the old PDF. (The backups are there if the database itself must go back.)

**What it does not do:** issue new certificates by itself (that is `verify issue` from the owner's computer, or `cert-admin add` for the finals, below),
change an organiser's certificate before the organisers are published (see "The organisers' certificates"), publish a held-back code, and change the cards on the
players' studio pages (they hold only the code, which does not change).

### The finals certificates (winners and finalists)

The top five studios are the winners (`ACH`, places 1 to 5; the four members of a team share their place), every other finalist is `APP` (place 6
and up). The winners' design is its own file, `ach-template.svg`. Three things matter and all three are checked by the tools:

* **Only the name and the studio can change.** `cert-admin edit` rewrites those two fields of one record and nothing else: the code, the place, the
  date and the status are not part of what it writes. The QR code on a certificate is drawn from its code, so a corrected certificate carries the very
  same QR code, and every certificate already handed out or printed stays valid.
* **The QR code is read back before anything is printed.** `python -m l3mon verify pdfs` fills the design, then decodes the QR code it just drew, the way
  a phone would (an independent reader that also checks every error-correction word), and compares it with `https://verify.l3m0nctf.xyz/<CODE>`.
  One mismatch stops the whole run and nothing is printed. `--check-only` does this without printing.
* **A PDF cannot go on the wrong code.** Every PDF the tool prints is titled with its own code. `cert-admin add`, `edit` and `put-pdf` refuse a PDF
  whose title names another code, or none.

**The list.** One JSON file lists the certificates: for a winner `verify_code`, `category` (`ACH`), `issue_date`, `source_ref`, `username`,
`studio_name`, `studio_rank` (1 to 5); for an organiser `verify_code`, `category` (`ORG`), `issue_date`, `source_ref`, `name`. Codes are made with
`verify issue` (or kept from an earlier run); the list is read strictly (unknown fields, a wrong place, a name with braces, two entries with the same
code or the same five letters are refused with the entry that is wrong).

**On the laptop (needs Chrome):**

```bash
python -m l3mon verify pdfs --template ach-template.svg --rows finals-rows.json --out pdfs --check-only      # read every QR code back first
python -m l3mon verify pdfs --template ach-template.svg --rows finals-rows.json --out pdfs                   # one <CODE>.pdf each
```

**On the VM, once (the owner's yes first, because it changes the platform VM).** The new tools and the winners' design go in, then the database is
brought to schema 3 (it keeps a backup), then the certificates are published, then the self-test proves the other certificates did not change:

```bash
sudo bash tools/ops/cert-admin-update.sh --dry-run --template-ach /tmp/ach-template.svg      # look first (from ~/L3m0nCTF, the release with these tools)
sudo bash tools/ops/cert-admin-update.sh --template-ach /tmp/ach-template.svg
cert-admin upgrade-db                                    # once: schema 2 -> 3, five winning places; backup kept
cert-admin selftest                                      # must say OK before anything is added
cert-admin add --rows ~/finals-rows.json --pdf-dir ~/pdfs --dry-run
cert-admin add --rows ~/finals-rows.json --pdf-dir ~/pdfs        # the records, the pages and the PDFs in one checked step
cert-admin selftest                                      # OK again: the 1,250 participant pages did not change
```

`add` puts exactly the new pages and PDFs on the live site (it refuses if any other file would differ) and stores the records in the same step; an
organiser in the list is stored in the record only, until the organisers are published (next section: from then on an organiser added with `add` gets his page and
his PDF in the same step, and the PDF must be in the folder). It never changes a record that exists: the same list run again only
makes the live files match, so a run that stopped half way is finished by running the same command again.

**Changing a name or a studio later** (the code, the place and the date stay): make the corrected certificate on the laptop, upload it, run `edit`:

```bash
python -m l3mon verify pdfs --template ach-template.svg --rows finals-rows.json --code L3M0N26-ACH-XXXXX --name "Real Name" --studio "Real Studio" --out fixed
cert-admin edit L3M0N26-ACH-XXXXX --name "Real Name" --studio "Real Studio" --pdf ~/fixed/L3M0N26-ACH-XXXXX.pdf --dry-run
cert-admin edit L3M0N26-ACH-XXXXX --name "Real Name" --studio "Real Studio" --pdf ~/fixed/L3M0N26-ACH-XXXXX.pdf
```

`--name` or `--studio` alone is fine. `finals-rows.json` on the laptop only has to keep the code, the place and the date right: they never change, so it
does not matter that the names in it are out of date after an `edit` (`cert-admin find "text"` shows what the record holds now). The `put-pdf` and
`withdraw` commands work on winners too.

**The real names, all at once (after the finals).** Copy `finals-rows.json`, type the real names and studios into the copy and change nothing else in it
(the code, the place, the date and the source must stay as they are, or the command refuses), then make the PDFs of the entries that changed and apply
the list:

```bash
python -m l3mon verify pdfs --template ach-template.svg --rows finals-rows-real.json --out real                  # the first time every name changes: all of them
python -m l3mon verify pdfs --template ach-template.svg --rows finals-rows-real.json --out real --code CODE       # a later correction: only that code (repeat --code for more)
cert-admin edit-many --rows ~/finals-rows-real.json --pdf-dir ~/real --dry-run      # says which of the 20 change, from what to what
cert-admin edit-many --rows ~/finals-rows-real.json --pdf-dir ~/real                  # one backup, one check, all of them or none
```

An entry that already matches the record (and the live page) is left alone. The folder must hold a PDF for every entry that changes; a PDF for an entry that does
not change is refused, unless it is identical to the one already live (so the folder can be reused for a later correction). If a run stops half way ("THE LIVE SITE MAY
BE HALF UPDATED"), run the same command again with the same files: it sees which live files are behind the record and finishes them.
**Keep the winners' design on the VM exactly as it was when the winners were published**: every later check compares against it, so `selftest` and
`edit` stop if it is missing or different.

### The organisers' certificates

The organisers are in the record from the start (`ORG`, role "Organizer", 12 December 2026) but had no page. Their certificates are **the designer's own PDFs**
(Canva): nothing is printed on the server, and the server only checks and stores them. Publishing is one checked step, like the winners'.

**The files.** One single-page PDF per organiser, named `<CODE>.pdf` and **titled with its own code** (`Certificate of Recognition · L3m0n CTF 2026 · <CODE>`; the
server refuses a PDF whose title names another code, or none). A designer's multi-page export is split page by page with any PDF tool. **Before anything goes up,
read every page's QR code back and compare it with the code printed on the same page** (it must decode to `https://verify.l3m0nctf.xyz/<CODE>`): the first export of
the organisers' certificates had one page whose printed code and QR carried an extra character, and its QR led to an address that does not exist. Such a page is
corrected on a copy (the designer's file stays as received) or sent back to be re-exported.

**The list.** The same JSON as `add` takes, one entry per organiser and **every organiser of the record, none left out**: `verify_code`, `category` (`ORG`),
`issue_date`, `source_ref` (as the record has it) and `name` (**as printed on the certificate**). Each entry must match its record in everything but the name; where
the certificate shows a fuller name than the record, the record is corrected to the certificate's in the same step.

**On the VM, once (the owner's yes first, because it changes the platform VM).**

```bash
sudo bash tools/ops/cert-admin-update.sh --dry-run --template-org tools/ops/cert-admin-org-design.svg      # from ~/L3m0nCTF, the release with these tools
sudo bash tools/ops/cert-admin-update.sh --template-org tools/ops/cert-admin-org-design.svg
cert-admin selftest                                       # OK before anything is published
cert-admin publish-organisers --rows ~/org-rows.json --pdf-dir ~/org-pdfs --dry-run      # says which names change, from what to what
cert-admin publish-organisers --rows ~/org-rows.json --pdf-dir ~/org-pdfs                 # the records, the pages and the PDFs in one checked step
cert-admin selftest                                       # OK again: the other certificates did not change
```

`org-template.svg` is only the server's way to tell the organisers' certificates from ones it would have to print (it is never printed from; it holds no name and no
code). Install it once and never change it. The step refuses before it writes anything unless: the list holds every valid organiser of the record and nothing
else, every entry matches its record (code, date, source), nothing is held back or withdrawn in it, every PDF is a plain one-page PDF titled with its own code, and
no other PDF is in the folder. Then, exactly like `add`, it builds the whole site twice from copies of the record and refuses unless the only difference is the
organisers' new pages and PDFs, backs up the real record, corrects the names, sets the flag `organisers_published` in it (from then on every build of the site, the
selftest included, has the organisers' pages), and swaps the files in. The pages are public like every other certificate page, and carry the same "do not index"
header. If it stops during the swap it says `HALF UPDATED`: **run the same command again**.

**Later.** A name is corrected by running the same command again with the corrected list and the new PDFs of **only** the organisers who change: the others are left
alone, and a PDF for an organiser whose name does not change is refused (unless it is the one already live). `cert-admin put-pdf CODE --pdf FILE` replaces only a PDF.
A new organiser is made with `verify issue` on the laptop and put on with `cert-admin add` (list + PDF). **The way back** from a certificate put on a wrong code is
`cert-admin withdraw CODE "why"`: the page then says the certificate was withdrawn, without any name, and the PDF is removed.

### One-time set-up (the owner, after his yes: it changes the platform VM)

1. Give the person access: the two roles let him sign in through the IAP tunnel as a normal user without sudo (run on the owner's computer):
   ```bash
   gcloud projects add-iam-policy-binding <project id> --member="user:<his Google address>" --role="roles/iap.tunnelResourceAccessor"
   gcloud projects add-iam-policy-binding <project id> --member="user:<his Google address>" --role="roles/compute.osLogin"
   ```
   and `roles/compute.viewer` if `gcloud compute ssh` reports that it may not read the VM. The person signs in once (Console -> Compute Engine -> VM
   instances -> `l3mon-app` -> **SSH**), then types `id` to see his name: his Google address with every other character turned into `_`.
2. Copy up the master, the design and the sponsor folder the live site was built with, and run the set-up (`--dry-run` first):
   ```bash
   gcloud compute scp credentials.sqlite par-template.svg <VM>:/tmp/ --zone=<zone> --tunnel-through-iap
   gcloud compute scp --recurse sponsors <VM>:/tmp/ --zone=<zone> --tunnel-through-iap
   # on the VM, from ~/L3m0nCTF (the release that has tools/ops/cert-admin-setup.sh):
   sudo bash tools/ops/cert-admin-setup.sh --dry-run --master /tmp/credentials.sqlite --template /tmp/par-template.svg --sponsors /tmp/sponsors \
        --held-back "L3M0N26-PAR-ZBJMZ" --user <his name> --user <the owner's name>
   sudo bash tools/ops/cert-admin-setup.sh --master /tmp/credentials.sqlite --template /tmp/par-template.svg --sponsors /tmp/sponsors \
        --held-back "L3M0N26-PAR-ZBJMZ" --user <his name> --user <the owner's name>
   rm -r /tmp/credentials.sqlite /tmp/par-template.svg /tmp/sponsors
   ```
3. As one of those users in a NEW SSH window: `cert-admin selftest` must say `OK`. It builds the whole site again in a scratch folder and compares:
   if it says the design or the sponsors differ, the files copied up are not the ones the live site was built with: stop and ask.

### The person's day-to-day use

Make the corrected certificate on your own computer. Put it on the VM: in the browser SSH window use **Upload file** (the gear menu), or from a
computer with `gcloud`: `gcloud compute scp new.pdf <VM>:~/ --zone=<zone> --tunnel-through-iap`. Then on the VM: `cert-admin find ...`, the
`rename ... --dry-run`, the real `rename`. Open the page it prints (browsers that already loaded the page keep the old one for up to 5 minutes).

### Taking the master home

```bash
gcloud compute scp <VM>:/etc/l3mon/verify/private/credentials.sqlite D:/l3m0nCTF/private-verify/credentials-from-the-vm.sqlite --zone=<zone> --tunnel-through-iap
```

Do this after changes and keep it with the other backups: the file is the only record of the codes. The teammate gets this copy, not an older one.

## Keeping it alive for years

A certificate is only worth something while its code can be checked. These are the things that can end that, and who looks after each. The
dates are the ones known in November 2026: check them again when this runbook is next used.

| What | Ends when | What to do, and who |
|---|---|---|
| The domain `l3m0nctf.xyz` | at its registrar's expiry date (the owner's notes; November 2027 when this was written) | renew every year, or set it to renew by itself, **well before** the date (owner, with the club mailbox that holds the registrar account). If the domain lapses, every printed QR code dies with it. |
| The platform VM (where the portal runs today) | when the VM is stopped after the events, or the cloud credit ends | **move the portal first** (next section), then stop the VM. Decide the permanent host before the finals. |
| Cloudflare's origin certificate on the VM | valid to 2041 | nothing until then; a new host gets its own. |
| The credentials database | if the only copy is lost (codes are random: it cannot be made again) | keep it in at least **two** places: the owner's laptop and an encrypted copy somewhere else the owner controls. Copy it again after every `issue` or `withdraw`. |
| The built site | (it can always be rebuilt from the database and the sponsor folder) | keep the last `verify-site.tgz` next to the database backup anyway: it is the fastest way back. |
| The people who know how | when the crew changes | this runbook; hand it on with the database. |

## Moving the portal off this VM (before the VM is ever stopped)

The published folder is the whole website. Any static host that can map `/<CODE>` to `c/<CODE>.html`, answer unknown addresses with `404.html`
(status 404) and send the headers of `deploy/nginx/snippets/verify-headers.conf` will do:

- **a small VM with nginx** and `deploy/nginx/verify/verify.conf` as it is (the least work, but a machine to keep paying for and patching);
- **Cloudflare (Pages, or a Worker like the landing page)**: free and with no server to look after, which suits "forever". It needs a small rule
  file for the `/<CODE>` mapping and the headers; to be prepared when the permanent host is decided.

Point the `verify` DNS record at the new host, check it with "Check that it works" above, and only then stop the old one.
