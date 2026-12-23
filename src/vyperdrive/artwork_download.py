# SPDX-License-Identifier: MIT
"""Bounded asynchronous public thumbnail fetching, separate from RetroArch."""
from __future__ import annotations
import hashlib,json,os,queue,struct,threading,time,zlib
from pathlib import Path
from urllib.parse import quote,urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError

HOSTS={"raw.githubusercontent.com","thumbnails.libretro.com"}
CATEGORIES={"Named_Boxarts","Named_Titles","Named_Snaps"}
MAX_IMAGE=4*1024*1024
MAX_DIM=2048

class _Redirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        p=urlsplit(newurl)
        if p.scheme!="https" or p.netloc not in HOSTS:raise URLError("Untrusted thumbnail redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def valid_png(data):
    if len(data)>MAX_IMAGE or not data.startswith(bytes.fromhex("89504e470d0a1a0a")):return False
    pos=8;first=True;idat=False
    while pos+12<=len(data):
        n=struct.unpack_from(">I",data,pos)[0];kind=data[pos+4:pos+8];end=pos+12+n
        if end>len(data):return False
        body=data[pos+8:pos+8+n]
        if zlib.crc32(kind+body)&0xffffffff!=struct.unpack_from(">I",data,pos+8+n)[0]:return False
        if first:
            if kind!=b"IHDR" or n!=13:return False
            w,h=struct.unpack_from(">II",body)
            if not (1<=w<=MAX_DIM and 1<=h<=MAX_DIM):return False
            first=False
        if kind==b"IDAT":idat=True
        if kind==b"IEND":return n==0 and idat and end==len(data)
        pos=end
    return False

def safe_name(title):
    return str(title).translate({c:95 for c in (38,42,47,58,96,60,62,63,92,124,34)}).strip()

def thumbnail_urls(system,category,title):
    name=quote(safe_name(title)+".png",safe="")
    repo=quote(system.replace(" ","_"),safe="-_")
    return (f"https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/{category}/{name}",
            f"https://thumbnails.libretro.com/{quote(system,safe='')}/{category}/{name}")

class ThumbnailDownloader:
    def __init__(self,cache:Path,playlists:Path|None=None,fetch=None):
        self.cache=Path(cache);self.playlists=playlists
        self.q=queue.LifoQueue(maxsize=8);self.lock=threading.Lock()
        self.results={};self.pending=set();self.retry={};self.labels={}
        self.stop=threading.Event()
        self.fetch=fetch or self._fetch
        self.worker=threading.Thread(target=self._run,name="VyperDrive-cover-fetch",daemon=True)
        self.worker.start()
    def _key(self,system,category,title):
        return hashlib.sha256(json.dumps([system,category,title],ensure_ascii=False).encode("utf-8")).hexdigest()
    def lookup(self,system,category,title,rom_path,enabled=True):
        if category not in CATEGORIES or not system or not title:return None
        key=self._key(system,category,title);now=time.time()
        # Bounded disk lookups, no network on the rendering thread.
        with self.lock:
            if key in self.results:return self.results[key]
            if key in self.pending or self.retry.get(key,0)>now:return None
        path=self.cache/key[:2]/(key+".png");miss=path.with_suffix(".miss")
        if path.is_file():
            with self.lock:self.results[key]=path
            return path
        if miss.is_file():
            try:until=float(miss.read_text())
            except (OSError,ValueError):until=0
            if until>now:
                with self.lock:self.retry[key]=until
                return None
        if not enabled or self.stop.is_set():return None
        with self.lock:
            if key in self.pending:return None
            self.pending.add(key)
        try:self.q.put_nowait((key,system,category,title,Path(rom_path),path))
        except queue.Full:
            with self.lock:self.pending.discard(key)
        return None
    def _label(self,system,path):
        if self.playlists is None:return None
        if system not in self.labels:
            labels={}
            try:
                p=self.playlists/(system+".lpl")
                if p.stat().st_size<=16*1024*1024:
                    for item in json.loads(p.read_text(encoding="utf-8-sig")).get("items",[]):
                        value=str(item.get("path","")).split("#",1)[0]
                        if value and item.get("label"):labels[os.path.normcase(os.path.normpath(value))]=str(item["label"])
            except (OSError,ValueError,TypeError):pass
            self.labels[system]=labels
        return self.labels[system].get(os.path.normcase(os.path.normpath(str(path))))
    def _fetch(self,url):
        with build_opener(_Redirect()).open(Request(url,headers={"User-Agent":"VyperDrive artwork downloader","Accept":"image/png"}),timeout=5) as response:
            if response.headers.get("Content-Type","").split(";")[0].lower()!="image/png":raise ValueError("Not PNG")
            data=response.read(MAX_IMAGE+1)
            if not valid_png(data):raise ValueError("Invalid PNG")
            return data
    def _run(self):
        while not self.stop.is_set():
            try:item=self.q.get(timeout=.4)
            except queue.Empty:continue
            key,system,category,title,rom_path,path=item
            good=False;transient=False
            try:
                label=self._label(system,rom_path)
                names=list(dict.fromkeys(n for n in (label,title) if n))
                # Exact playlist/filename matches only; no broad fuzzy web
                # searches which could attach a different game's cover.
                for name in names:
                    for url in thumbnail_urls(system,category,name):
                        if self.stop.is_set():break
                        try:
                            data=self.fetch(url)
                            if not valid_png(data):raise ValueError("Invalid PNG")
                            path.parent.mkdir(parents=True,exist_ok=True)
                            tmp=path.with_suffix(".part")
                            with tmp.open("wb") as out:out.write(data)
                            os.replace(tmp,path)
                            with self.lock:self.results[key]=path
                            good=True
                            break
                        except HTTPError as e:
                            if e.code not in (404,410):transient=True
                            if e.code==429:self.stop.wait(10)
                        except (OSError,URLError,ValueError):transient=True
                        self.stop.wait(.30)
                    if good or self.stop.is_set():break
            except (OSError,ValueError,TypeError):transient=True
            finally:
                if not good and not self.stop.is_set():
                    until=time.time()+(300 if transient else 86400)
                    try:
                        path.parent.mkdir(parents=True,exist_ok=True)
                        path.with_suffix(".miss").write_text(str(until))
                    except OSError:pass
                    with self.lock:self.retry[key]=until
                with self.lock:self.pending.discard(key)
                self.q.task_done()
            self.stop.wait(.30)
    def close(self):
        self.stop.set()
