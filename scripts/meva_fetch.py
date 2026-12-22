"""List and download individual MEVA UAV clips from the 26 GB tar without downloading all of it.

How it works: a tar file is a chain of 512-byte headers, each followed by the file's data.
HTTP Range requests let us read only the headers (to list clips) and then only the chosen clips.
Data: MEVA (Kitware/IARPA), CC BY 4.0, https://mevadata.org
Usage:
  python scripts/meva_fetch.py --list
  python scripts/meva_fetch.py --get NAME [NAME ...] --out data/raw/meva
"""
import argparse, os, sys
import requests

URL = "https://mevadata-public-01.s3.amazonaws.com/uav-drop-01/meva-uav-drop-01.tar"

def http_reader(url):
    def read(offset, n):
        r = requests.get(url, headers={"Range": f"bytes={offset}-{offset + n - 1}"}, timeout=60)
        if r.status_code != 206:
            sys.exit(f"Server did not honour the range request (HTTP {r.status_code}).")
        return r.content
    return read

def file_reader(path):  # used by the self-test
    def read(offset, n):
        with open(path, "rb") as f:
            f.seek(offset); return f.read(n)
    return read

def _octal(b):
    s = b.split(b"\0", 1)[0].strip()
    return int(s, 8) if s else 0

def list_members(read):
    """Yield (name, data_offset, size) for every regular file in the tar."""
    off, long_name, pax_name = 0, None, None
    while True:
        h = read(off, 512)
        if len(h) < 512 or h == b"\0" * 512:
            return
        size, flag = _octal(h[124:136]), h[156:157]
        name = h[0:100].split(b"\0", 1)[0].decode()
        prefix = h[345:500].split(b"\0", 1)[0].decode()
        if prefix: name = prefix + "/" + name
        data_off = off + 512
        if flag == b"L":                       # GNU long name: next data block holds the name
            long_name = read(data_off, size).split(b"\0", 1)[0].decode()
        elif flag in (b"x", b"g"):             # pax header: may carry path=
            for line in read(data_off, size).decode(errors="ignore").splitlines():
                if " path=" in line: pax_name = line.split(" path=", 1)[1]
        elif flag in (b"0", b"\0", b"7"):
            yield (pax_name or long_name or name), data_off, size
            long_name = pax_name = None
        off = data_off + (size + 511) // 512 * 512

def download(url, data_off, size, dest):
    tmp = dest + ".part"
    with requests.get(url, headers={"Range": f"bytes={data_off}-{data_off + size - 1}"}, stream=True, timeout=60) as r:
        if r.status_code != 206: sys.exit(f"Range request refused (HTTP {r.status_code}).")
        done = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk); done += len(chunk)
                print(f"\r  {done / 1e6:8.1f} / {size / 1e6:.1f} MB", end="", flush=True)
    print()
    if os.path.getsize(tmp) != size: sys.exit("Size mismatch: download incomplete, run again.")
    os.replace(tmp, dest)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--get", nargs="*")
    ap.add_argument("--out", default="data/raw/meva")
    a = ap.parse_args()
    members = list(list_members(http_reader(URL)))
    if a.list or not a.get:
        total = 0
        for name, _, size in members:
            total += size; print(f"{size / 1e6:9.1f} MB  {name}")
        print(f"{len(members)} files, {total / 1e9:.1f} GB in total")
        return
    os.makedirs(a.out, exist_ok=True)
    wanted = {n: (o, s) for n, o, s in members if os.path.basename(n) in a.get or n in a.get}
    for g in a.get:
        if not any(g in (n, os.path.basename(n)) for n in wanted): print("Not found:", g)
    for name, (o, s) in wanted.items():
        dest = os.path.join(a.out, os.path.basename(name)); print("Downloading", name)
        download(URL, o, s, dest)
    print("Done.")

if __name__ == "__main__":
    main()
