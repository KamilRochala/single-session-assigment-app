# Aimomo Assignments — simple IP version

A tiny assignment page for a classroom network, running on port **2137**.
No login, no accounts, no database — **your IP address is your identity**.
Python 3 standard library only; nothing to install.

## Run it

```sh
python3 server.py
```

- Teacher's machine: <http://localhost:2137> (on startup the server also
  prints the network address for students, e.g. `http://192.168.1.20:2137`)
- On macOS, allow incoming connections if the firewall asks.

## How roles work

- Opened **on the teacher's machine** (localhost or its own LAN IP) → you are
  the **host**.
- Opened from **any other device** → you are a **student**, identified by that
  device's IP address. The page header shows your IP.

**Host page**

- **Your tasks** — drag & drop (or click) to upload files; students download them.
- **Handed-in assignments** — every student's files, grouped by the name they
  entered (big and bold; their IP is shown small at the bottom of each file
  record), plus one **Download ALL as ZIP** button.

**Student page**

- **Task** — the teacher's files to download.
- **Your assignment** — type your **name and surname** (required, every
  upload), then drag & drop your files. They go into a folder named by your
  IP; only you (that IP) and the host can download them. Asking for another
  IP's file is refused by the server.

**Renaming on host download:** the name a student types is stored next to
each file. When the **host** downloads a handed-in file whose name doesn't
already match that name, the download is renamed to the entered name
(spaces removed) with the original extension kept — e.g. student uploads
`homework1.pdf` as `Anna Kowalska`, the host downloads `AnnaKowalska.pdf`.
The stored file keeps its original name, students downloading their own
files also keep the original name, and **Download ALL as ZIP** contains just
the renamed files flat in the ZIP root — no folders (duplicates get
` (2)`, ` (3)`…). Folders cannot be uploaded, by drag & drop or file picker;
only individual files.

## Data & backup

Everything is plain files under `./data/`:

```
data/tasks/                    host uploads
data/submissions/<ip>/         one folder per student IP
```

Back up by copying the `data/` folder. Limit: **50 MB per file**, any type,
individual files only (no folder uploads).

## Things to know

- The host page must be opened **on the teacher's machine itself**. Opening it
  from another device makes that device a student.
- If a student's device gets a new IP (DHCP), their old files stay under the
  old IP folder — the host still sees them, the student sees an empty pile.
- Two students sharing one device/IP share one pile.
- This is a trusted-LAN tool over plain HTTP. Don't expose it to the internet.
