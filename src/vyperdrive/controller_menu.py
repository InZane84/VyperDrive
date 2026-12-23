# SPDX-License-Identifier: MIT
"""Controller-specific radial actions. The mouse UI remains independent."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
from typing import Callable
import sdl2
from .console_library import ConsoleLibrary
from .game_preferences import GamePreferences

@dataclass
class Entry:
    label: str
    detail: str = ""
    action: Callable[[], None] | None = None
    branch: bool = False
    preview: Callable[[],Path|None] | None = None
    rom_path: Path | None = None
    favorite: bool = False

class ControllerCatalog:
    def __init__(self, wheel):
        self.wheel=wheel
        self.o=wheel.overlay
        self.downloader=None
        self._automatic_core_manager=None
        self.library=None
        self.library_filter="All Games"
        self.library_view="All Games"
        self.preferences=GamePreferences()
        self.custom_folder=False
        root=os.environ.get("VYPERDRIVE_ROM_ROOT")
        if root and Path(root).is_dir():self.library=ConsoleLibrary(root)

    def branch(self,label,provider,detail="Open options"):
        return Entry(label,detail,lambda:self.wheel.push(label,provider),True)
    def action(self,label,fn,detail=""):
        return Entry(label,detail,fn)
    def status(self,label,detail=""):
        return Entry(label,detail)
    def toggle(self,label,obj,attr,save=None):
        def change():
            setattr(obj,attr,not getattr(obj,attr))
            if save:save()
        return self.action(label,change,"ON" if getattr(obj,attr) else "OFF")
    def choose(self,label,values,get,set_value,detail=None):
        def provider():
            return [self.action(str(name),lambda v=value:(set_value(v),self.wheel.back()), "SELECTED" if get()==value else "Select")
                    for name,value in values()]
        return self.branch(label,provider,str(get()) if detail is None else detail)
    def number(self,label,get,set_value,lo,hi,step,default=None):
        def formatted(v):
            return str(v) if isinstance(v,int) else f"{v:.3f}".rstrip("0").rstrip(".")
        def update(delta):
            value=get()
            new=max(lo,min(hi,value+delta))
            set_value(int(round(new)) if isinstance(value,int) else round(new,5))
        def provider():
            items=[self.action(f"- {formatted(step)}",lambda:update(-step),"Decrease"),
                   self.action(f"+ {formatted(step)}",lambda:update(step),"Increase"),
                   self.action("Minimum",lambda:set_value(lo),formatted(lo)),
                   self.action("Maximum",lambda:set_value(hi),formatted(hi))]
            if default is not None: items.append(self.action("Reset",lambda:set_value(default),formatted(default)))
            items.append(self.action("Done",self.wheel.back,f"Value {formatted(get())}"))
            return items
        return Entry(label,"Current "+formatted(get()),
                     lambda:self.wheel.push(label,provider,tip=lambda:"CURRENT VALUE  "+formatted(get())),True)
    def text(self,label,get,set_value):
        def enter():
            buf=[str(get())]
            def append(c):buf[0]+=c
            def chars(group):return [self.action(c if c!=" " else "SPACE",lambda c=c:append(c), "Add character") for c in group]
            def done():
                previous=self.wheel.page
                set_value(buf[0])
                if self.wheel.page is previous:self.wheel.back()
            def provider():
                return [self.branch("A–I",lambda:chars("abcdefghi")),
                        self.branch("J–R",lambda:chars("jklmnopqr")),
                        self.branch("S–Z",lambda:chars("stuvwxyz")),
                        self.branch("CAPS",lambda:[self.branch("A–I",lambda:chars("ABCDEFGHI")),self.branch("J–R",lambda:chars("JKLMNOPQR")),self.branch("S–Z",lambda:chars("STUVWXYZ"))]),
                        self.branch("0–9",lambda:chars("0123456789")),
                        self.branch("Symbols",lambda:[self.branch("Path",lambda:chars("/:._-~\\ ")),self.branch("Other",lambda:chars("@#!$%&*+=?,[]()"))]),
                        self.action("Backspace",lambda:buf.__setitem__(0,buf[0][:-1])),
                        self.action("Clear",lambda:buf.__setitem__(0,"")),
                        self.action("Apply",done,"Save value")]
            self.wheel.push(label,provider,tip=lambda:"VALUE: "+buf[0])
        return Entry(label,str(get()) or "(empty)",enter,True)

    def root(self):
        return [Entry("Games","Cover-art library",self.wheel.open_games,True),
                self.branch("Cores",self.cores,"Load and configure"),
                self.branch("Saves",self.saves,"Quick save and load (L3)" if self._loaded() else "Save and restore"),
                self.branch("Controls",self.controls,"Map every input"),
                self.branch("Video",self.video,"Display and shaders"),
                self.branch("Theme",self.theme,"Style and sprites"),
                self.branch("Font",self.font,"Text and scale"),
                self.branch("Network",self.network,"Multiplayer settings"),
                self.branch("Debug",self.debug,"Tools and scripts"),
                self.branch("System",self.system,"Pause, reset, quit")]

    def _set(self,obj,attr,value,save=None):
        setattr(obj,attr,value)
        if save:save()
    def _loaded(self):return self.o.core is not None and self.o.core.game_loaded
    def _has_core(self):return self.o.core is not None
    def confirm(self,title,fn):
        self.wheel.push(title,lambda:[self.action("Confirm",lambda:(self.wheel.back(),fn())),self.action("Cancel",self.wheel.back)])
    def _files(self,directory,ext,select,kind):
        # Each visited directory has its own stack level. Large lists scroll in pages.
        directory=Path(directory)
        def provider():
            items=[self.branch("Up",lambda:self._files(directory.parent,ext,select,kind),str(directory.parent))] if directory.parent!=directory else []
            try:
                paths=sorted(directory.iterdir(),key=lambda p:(not p.is_dir(),p.name.lower()))
            except OSError as exc:
                return items+[self.status("Unavailable",str(exc))]
            for p in paths:
                if not self.o.show_hidden_dirs and p.name.startswith("."):continue
                if p.is_dir():
                    items.append(self.branch(p.name,lambda p=p:self._files(p,ext,select,kind), "Folder"))
                elif p.suffix.lower() in ext():
                    item=self.action(p.name,lambda p=p:select(p),kind)
                    if kind=="ROM":item.preview=lambda p=p:self.rom_art(p)
                    items.append(item)
            if not items:items=[self.status("Empty","No matching files")]
            return items
        return provider()
    def _browse(self,label,dir,ext,select,kind):
        return self.branch(label,lambda:self._files(dir,ext,select,kind),str(dir))
    def rom_art(self,p):
        _,category=self.o._art_categories[self.o._art_category_idx]
        return self.o.artwork.get_artwork_path(self.o.core_name,p,category=category)
    def _select_game(self,p):
        self.o._hovered_rom=p
        self.wheel.push(p.stem,lambda:[
            self.action("Launch game",lambda:self.o.on_load_rom(p),"Start playing") if self._has_core() else self.status("Load core first","Choose a core in Cores"),
            self.action("Artwork view",self._cycle_art,self.o._art_categories[self.o._art_category_idx][0]),
            self.action("Back",self.wheel.back)],tip=lambda:p.name,preview=lambda:self.rom_art(p))
    def _cycle_art(self):
        self.o._art_category_idx=(self.o._art_category_idx+1)%len(self.o._art_categories)
    def games(self):
        o=self.o
        ext=lambda:o.valid_extensions
        return [self._browse("Browse games",o.rom_dir,ext,self._select_game,"ROM"),
                self._browse("Home",Path.home(),ext,self._select_game,"ROM"),
                self._browse("Start folder",o.start_dir,ext,self._select_game,"ROM"),
                self.toggle("Hidden folders",o,"show_hidden_dirs"),
                self.action("Refresh library",o.refresh_rom_list),
                self.action("Artwork view",self._cycle_art,o._art_categories[o._art_category_idx][0])]

    def game_entries(self):
        query=self.wheel.game_search.casefold().strip()
        if self.library is not None and not self.custom_folder:
            def entry(g):
                def preview():
                    _,category=self.o._art_categories[self.o._art_category_idx]
                    return self.o.artwork.get_artwork_path("",g.path,category=category,system_name=g.art_system)
                return Entry(g.label,g.system,lambda:self.launch_catalog_game(g),False,preview,
                             rom_path=g.path,favorite=self.preferences.is_favorite(g.path))
            matches=self.library.entries(self.library_filter,query)
            return [entry(g) for g in self.preferences.filter_entries(matches,self.library_view)]
        return [Entry(p.stem,p.name,lambda p=p:self.launch_game(p),False,lambda p=p:self.rom_art(p))
                for p in self.o.rom_files if query in p.stem.casefold()]

    def mark_played(self,path):
        # Only the frontend's successful boot callback calls this.
        if path is None:return
        try:self.preferences.mark_played(path)
        except (OSError,ValueError) as exc:print("[LIBRARY] Could not record recent game:",exc)

    def set_library_view(self,view):
        if self.library is None:return
        if view not in ("All Games","Favorites","Recently Played"):return
        self.library_view=view
        self.library_filter="All Games"
        self.custom_folder=False
        self.wheel.game_search=""
        self.wheel.notice=""
        self.wheel.return_to_gallery()

    def toggle_selected_favorite(self):
        page=next((p for p in reversed(self.wheel.stack) if p.kind=="carousel"),None)
        if page is None or self.custom_folder or self.library is None:return
        entry=page.items[page.selected] if page.items else None
        if entry is None or entry.rom_path is None:
            self.wheel.notice="No catalog game selected."
            return
        old_index=page.selected
        try:enabled=self.preferences.toggle(entry.rom_path)
        except (OSError,ValueError) as exc:
            self.wheel.notice=f"Could not change favorite: {exc}"
            return
        self.wheel.return_to_gallery()
        page=self.wheel.page
        if page and page.kind=="carousel":
            page.selected=min(old_index,len(page.items)-1)
            self.wheel.carousel.reset(page.items,page.selected)
        self.wheel.notice="Added to Favorites" if enabled else "Removed from Favorites"

    def cycle_console(self,delta):
        if self.library is None:return
        filters=self.library.filters
        current=self.library_filter if self.library_filter in filters and not self.custom_folder else filters[0]
        self.custom_folder=False
        self.library_filter=filters[(filters.index(current)+delta)%len(filters)]
        self.wheel.notice=""
        self.wheel.return_to_gallery()

    def refresh_library(self):
        self.o.refresh_rom_list()
        self.o.artwork.clear_local_index()
        if self.library is not None:
            self.library.refresh()
            if self.library_filter not in self.library.filters:self.library_filter="All Games"
        self.wheel.return_to_gallery()

    def automatic_cores(self):
        if self._automatic_core_manager is None:
            from .automatic_core_manager import AutomaticCoreManager
            self._automatic_core_manager=AutomaticCoreManager()
        return self._automatic_core_manager

    def _core_manager_options(self,system,core,game=None):
        manager=self.automatic_cores()
        info=manager.status(core)
        # Cancel/Back first, so repeated A cannot accidentally authorize an install.
        items=[self.action("Back",self.wheel.back,"No change")]
        if info.state in ("missing","failed"):
            if manager.busy() is None:
                items.append(self.action("Download core",lambda:manager.start(core),
                                         "Official Libretro Windows x64"))
            else:
                items.append(self.status("Download busy","Wait for the current download"))
        elif info.state=="downloading":
            items.append(self.status("Downloading core","In background; do not reinstall"))
        elif info.state=="installed" and game is not None:
            def play():
                self.wheel.back()
                self.launch_catalog_game(game)
            items.append(self.action("Play game",play,"Use installed "+manager.name(core)))
        items.append(self.status(info.label,info.detail))
        return items

    def _offer_missing_core(self,g):
        if os.name!="nt":
            self.wheel.notice=f"No compatible test core installed for {g.system}."
            return
        self.wheel.refresh_periodic=True
        self.wheel.push(g.system+" core",lambda:self._core_manager_options(g.system,g.core,g),
                        tip=lambda:self.automatic_cores().status(g.core).detail)

    def core_availability(self):
        manager=self.automatic_cores()
        self.wheel.refresh_periodic=True
        return [self.branch(system,lambda system=system,core=core:self._core_manager_options(system,core),
                            info.label+" - "+manager.name(core))
                for system,core,info in manager.systems()]

    def launch_catalog_game(self,g):
        # Automatic library selections use the fixed private launcher directory,
        # not a folder changed by the independent manual core browser.
        core_dir=self.automatic_cores().core_dir if os.name=="nt" else self.o.core_dir
        target=self.library.core_path(g,core_dir)
        if target is None:
            self._offer_missing_core(g)
            return
        # ZIP is prepared by the frontend using the selected core capabilities.
        if g.path.suffix.lower()==".7z":
            self.wheel.notice="7z extraction is not supported yet; use a standalone ROM or ZIP."
            return
        self.o._hovered_rom=g.path
        callback=getattr(self.o,"on_load_library_game",None)
        if callback:callback(g.path,target)
        else:self.launch_game(g.path)

    def launch_game(self,p):
        if not self._has_core():
            self.wheel.notice="Select an emulator core first."
            self.wheel.push("Choose core",self.cores)
            return
        self.o._hovered_rom=p
        self.o.on_load_rom(p)

    def search_games(self):
        self.wheel.open_game_search()

    def _set_library_folder(self,folder):
        folder=Path(folder).expanduser()
        if not folder.is_dir():raise ValueError("Folder does not exist")
        self.o.rom_dir=folder
        self.custom_folder=True
        self.library_view="All Games"
        self.o.refresh_rom_list()
        self.wheel.return_to_gallery()

    def _folders(self,folder):
        p=Path(folder)
        items=[self.action("Use this folder",lambda:self._set_library_folder(p),str(p))]
        if p.parent!=p:items.append(self.branch("Up",lambda:self._folders(p.parent),str(p.parent)))
        try:
            for child in sorted(p.iterdir(),key=lambda x:x.name.lower()):
                if child.is_dir() and (self.o.show_hidden_dirs or not child.name.startswith(".")):
                    items.append(self.branch(child.name,lambda child=child:self._folders(child),"Folder"))
        except OSError as exc:items.append(self.status("Cannot open",str(exc)))
        return items

    def library_options(self):
        o=self.o
        def clear():
            self.wheel.game_search=""
            self.wheel.return_to_gallery()
        views=[]
        if self.library is not None:
            views=[self.action("All games view",lambda:self.set_library_view("All Games"),"SELECTED" if self.library_view=="All Games" else "Show all games"),
                   self.action("Favorites",lambda:self.set_library_view("Favorites"),"SELECTED" if self.library_view=="Favorites" else f"{len(self.preferences.favorites)} saved"),
                   self.action("Recently played",lambda:self.set_library_view("Recently Played"),"SELECTED" if self.library_view=="Recently Played" else f"{len(self.preferences.recent)} titles")]
            if not self.custom_folder:views.append(self.action("Toggle favorite",self.toggle_selected_favorite,"L3 shortcut in gallery"))
        return views+[self.branch("Choose folder",lambda:self._folders(o.rom_dir),str(o.rom_dir)),
                self.branch("Home",lambda:self._folders(Path.home())),
                self.branch("Start folder",lambda:self._folders(o.start_dir)),
                self.text("Folder path",lambda:str(o.rom_dir),lambda value:self._set_library_folder(value)),
                self.action("Search",self.search_games,self.wheel.game_search or "All games"),
                self.action("Clear search",clear),
                self.action("Artwork view",self._cycle_art,o._art_categories[o._art_category_idx][0]),
                self.toggle("Hidden folders",o,"show_hidden_dirs"),
                self.toggle("Auto artwork download",o.artwork,"auto_download"),
                self.action("Refresh library",self.refresh_library)]

    def cores(self):
        o=self.o;ext=lambda:{".dll" if os.name=="nt" else ".so"};select=lambda p:o.on_load_core(p) if o.on_load_core else None
        items=[self._browse("Browse cores",o.core_dir,ext,select,"Load core"),
               self._browse("User cores",Path.home()/"emu",ext,select,"Load core"),
               self._browse("System cores",Path(os.environ.get("VYPERDRIVE_CORE_DIR","/usr/lib/libretro")),ext,select,"Load core"),
               self._browse("VyperDrive cores",Path.home()/".local/share/vyperdrive/cores",ext,select,"Load core"),
               self.toggle("Hidden folders",o,"show_hidden_dirs"),
               self.action("Refresh cores",o.refresh_core_list),
               self.branch("BIOS",self.bios,"Select or boot") if self._has_core() else self.status("BIOS","Load a core first"),
               self.branch("Core options",self.core_options,"All reported options"),
               self.branch("Downloader",self.core_download,"Browse installable cores"),
               self.branch("Console cores",self.core_availability,"Installed and missing cores")]
        return items
    def bios(self):
        o=self.o
        def set_bios(value):
            o.selected_bios_by_core[o.core_name]=value;o._save_bios_selections();o.apply_selected_bios()
        return [self.choose("Select BIOS",lambda:[("Auto","")]+[(p.name,p.name) for p in o.refresh_bios_list()],o.get_selected_bios,set_bios),
                self.action("Boot BIOS",o.on_boot_bios) if o.on_boot_bios else self.status("Boot BIOS","Unavailable"),
                self.action("Refresh BIOS",o.refresh_bios_list)]
    def core_options(self):
        o=self.o
        def groups():
            cats={}
            q=o._core_opt_filter.lower().strip()
            for key,choices in o.dynamic_option_choices.items():
                label=o.dynamic_option_labels.get(key,key)
                if not o.dynamic_option_visible.get(key,True) or not choices:continue
                if q and q not in (label+" "+key).lower():continue
                cat=o.dynamic_option_categories.get(key,"General").strip() or "General"
                cats.setdefault(cat,[]).append((key,label,choices))
            return cats
        def options(items):
            return [self.choose(label,lambda choices=choices:[(c,c) for c in choices],
                                lambda key=key,choices=choices:o.dynamic_core_options.get(key,choices[0]),
                                lambda v,key=key:o._save_core_option_change(key,v))
                    for key,label,choices in items]
        return [self.text("Search options",lambda:o._core_opt_filter,lambda v:setattr(o,"_core_opt_filter",v))]+[
            self.branch(cat,lambda items=items:options(items),f"{len(items)} options") for cat,items in groups().items()]
    def core_download(self):
        if self.downloader is None:
            from .core_downloader import CoreDownloaderPanel
            self.downloader=CoreDownloaderPanel(self.o.core_dir)
        d=self.downloader
        self.wheel.refresh_periodic=True
        def candidates():
            return [self.branch(n.replace("_libretro.so","").replace("_libretro.dll",""),lambda n=n:[self.action("Download / update",lambda:d.download_and_extract(n)),self.status("Status",d.status_msg)],"Installed" if (Path(d.core_dir)/n).is_file() else "Available")
                    for n in list(d.available_cores) if d.search_query.lower() in n.lower() and (not d.show_installed_only or (Path(d.core_dir)/n).is_file())]
        return [self.text("Install directory",lambda:d.core_dir,lambda v:(setattr(d,"core_dir",v),d._save_config())),
                self.text("Search cores",lambda:d.search_query,lambda v:setattr(d,"search_query",v)),
                self.toggle("Installed only",d,"show_installed_only"),
                self.action("Refresh catalog",d.refresh_core_list,d.status_msg),
                self.branch("Core catalog",candidates,f"{len(d.available_cores)} available"),
                self.status("Status",d.status_msg)]
    def _state_status(self,slot):
        callback=getattr(self.o,"get_active_state_status",None)
        return callback(slot) if callback and self._loaded() else "unavailable"

    def _quick_state(self,save):
        o=self.o
        if not self._loaded():return
        slot=o.state_slot
        key_fn=getattr(o,"get_active_content_key",None)
        expected=key_fn() if key_fn else None
        def execute():
            if not self._loaded() or (key_fn and key_fn()!=expected):
                self.wheel.notice="Game or core changed. Select the state again."
                return
            callback=o.on_save_state if save else o.on_load_state
            if callback is None:return
            ok=callback(slot)
            if ok:self.wheel.notice=f"{'Saved' if save else 'Loaded'} slot {slot}"
            elif getattr(o,"legacy_save_prompt",None) is None:
                self.wheel.notice=f"Could not {'save' if save else 'load'} slot {slot}; core may not support save states."
        status=self._state_status(slot)
        if save and status=="empty":
            execute()
        elif save:
            # Unknown status also receives a confirmation. The Cancel-first
            # radial prevents an accidental destructive overwrite.
            title=f"Overwrite slot {slot}?" if status=="saved" else f"Save to slot {slot}?"
            detail="Legacy state remains unchanged" if status=="legacy" else "Previous state may be replaced"
            self.wheel.push(title,lambda:[self.action("Cancel",self.wheel.back),
                                        self.action("Confirm save",lambda:(self.wheel.back(),execute()),detail)])
        else:
            self.wheel.push(f"Load slot {slot}?",lambda:[self.action("Cancel",self.wheel.back),
                                        self.action("Confirm load",lambda:(self.wheel.back(),execute()),"Current progress will be replaced")])

    def saves(self):
        o=self.o;slot=o.state_slot;status=self._state_status(slot)
        description={"saved":"Saved state","legacy":"Legacy state - ownership required","empty":"Empty slot","unavailable":"No game loaded"}.get(status,"State status unknown")
        slot_detail=f"Slot {slot} - {description}"
        preview=lambda:o.get_state_thumb_path(o.state_slot) if o.get_state_thumb_path else None
        return [self.action("Quick save",lambda:self._quick_state(True),slot_detail) if self._loaded() and o.on_save_state else self.status("Quick save","No game loaded"),
                self.action("Quick load",lambda:self._quick_state(False),slot_detail) if self._loaded() and o.on_load_state and status!="empty" else self.status("Quick load",slot_detail),
                self.choose("Active slot",lambda:[(f"Slot {i} - {self._state_status(i)}",i) for i in range(10)],lambda:o.state_slot,lambda v:setattr(o,"state_slot",v),slot_detail),
                self.action("Previous slot",lambda:setattr(o,"state_slot",(o.state_slot-1)%10)),
                self.action("Next slot",lambda:setattr(o,"state_slot",(o.state_slot+1)%10)),
                Entry("Preview",description,preview=preview)]

    def controls(self):
        o=self.o
        return [self.choose("Player port",lambda:[("Player 1",0),("Player 2",1)],lambda:o.active_port,lambda v:setattr(o,"active_port",v)),
                self.branch("Button mapping",self.bindings,"Controller / keyboard"),
                self.branch("Analog axes",self.native_axes) if getattr(o.core,"is_native_vyper",False) else self.status("Analog axes","Native core only"),
                self.branch("Stick tuning",self.native_tuning) if getattr(o.core,"is_native_vyper",False) else self.status("Stick tuning","Native core only"),
                self.action("Reset mappings",lambda:self.confirm("Reset mappings?",self.reset_controls))]
    def reset_controls(self):
        o=self.o
        if getattr(o.core,"is_native_vyper",False):
            o.core.get_native_profile(o.active_port).reset_defaults();o.core.save_native_profile(o.active_port)
        else:
            from .overlay import ControlBindings
            o.bindings_by_port[o.active_port]=ControlBindings()
            o.bindings_by_port[o.active_port].save(o._bindings_path_for(o.core_name,o.active_port))
    def bindings(self):
        o=self.o;native=getattr(o.core,"is_native_vyper",False)
        if native:
            from .vyper_native_core import NATIVE_PAD_ACTIONS
            rows=[(idx,label) for idx,label,_ in NATIVE_PAD_ACTIONS]
        else: rows=[(idx,label) for idx,label,_,_,_ in o.get_control_mapping_rows()]
        return [self.branch(label,lambda idx=idx:self.binding_choices(idx,native),"Remap") for idx,label in rows]
    def binding_choices(self,idx,native):
        o=self.o
        prof=o.core.get_native_profile(o.active_port) if native else o.bindings_for_port(o.active_port)
        pad=prof.pad_btn_for_bit if native else prof.pad_for_retro
        keys=prof.key_for_bit if native else prof.key_for_retro
        def save():
            if native:o.core.save_native_profile(o.active_port)
            else:prof.save(o._bindings_path_for(o.core_name,o.active_port))
        def bind(mapping,value):
            for k,v in list(mapping.items()):
                if v==value and k!=idx:del mapping[k]
            if value is None:mapping.pop(idx,None)
            else:mapping[idx]=value
            save()
        pads=[]
        for btn in range(sdl2.SDL_CONTROLLER_BUTTON_MAX):
            if btn==sdl2.SDL_CONTROLLER_BUTTON_GUIDE:continue
            name=sdl2.SDL_GameControllerGetStringForButton(btn)
            if name:pads.append((name.decode("utf-8","replace").upper(),btn))
        pads.extend([("LT",-100),("RT",-101),("Unbound",None)])
        # Expose the SDL keyboard vocabulary through scrollable choices, not a
        # keyboard-required rebinding prompt.
        keys_by_id={}
        for name in dir(sdl2):
            if not name.startswith("SDLK_"):continue
            code=getattr(sdl2,name)
            if not isinstance(code,int) or not code:continue
            text=sdl2.SDL_GetKeyName(code)
            if text:keys_by_id[code]=text.decode("utf-8","replace")
        key_values=sorted([(name,code) for code,name in keys_by_id.items()],key=lambda k:k[0].lower())+[("Unbound",None)]
        return [self.choose("Controller button",lambda:pads,lambda:pad.get(idx),lambda v:bind(pad,v)),
                self.choose("Keyboard key",lambda:key_values,lambda:keys.get(idx),lambda v:bind(keys,v))]
    def native_axes(self):
        o=self.o
        from .vyper_native_core import NATIVE_AXIS_SLOTS
        prof=o.core.get_native_profile(o.active_port)
        def change(slot,v):
            if v is None:prof.axis_map.pop(str(slot),None)
            else:prof.axis_map[str(slot)]=v
            o.core.save_native_profile(o.active_port)
        vals=[("Left X",0),("Left Y",1),("Right X",2),("Right Y",3),("LT",4),("RT",5),("Unbound",None)]
        return [self.choose(label,lambda:vals,lambda slot=slot:prof.axis_map.get(str(slot)),lambda v,slot=slot:change(slot,v)) for slot,label in NATIVE_AXIS_SLOTS]

    def native_tuning(self):
        o=self.o;prof=o.core.get_native_profile(o.active_port)
        save=lambda:o.core.save_native_profile(o.active_port)
        def num(label,attr,default):
            return self.number(label,lambda:getattr(prof,attr),lambda v:(setattr(prof,attr,v),save()),0,32767,500,default)
        return [num("Left deadzone","left_deadzone",4500),num("Right deadzone","right_deadzone",4500),
                num("Trigger threshold","trigger_threshold",8000)]+[
                    self.toggle(label,prof,attr,save) for label,attr in
                    [("Invert left X","invert_lx"),("Invert left Y","invert_ly"),("Invert right X","invert_rx"),("Invert right Y","invert_ry")]]

    def video(self):
        o=self.o;v=o.video
        return [self.action("Fullscreen",o.on_toggle_fullscreen or (lambda:None)),
                self.branch("Shaders",self.shaders,"Choose effects"),
                self.branch("Shader params",self.shader_params,"Fine tune effects"),
                self.toggle("CRT scanlines",v,"scanlines",v.save),
                self.number("Scanline alpha",lambda:v.scanline_alpha,lambda x:(setattr(v,"scanline_alpha",x),v.save()),16,220,8,96),
                self.toggle("Linear filter",v,"linear_filter",v.save),
                self.number("Gamma",lambda:v.gamma,lambda x:(setattr(v,"gamma",x),v.save()),.4,1.6,.05,1.0),
                self.number("Brightness",lambda:v.brightness,lambda x:(setattr(v,"brightness",x),v.save()),-.25,.25,.025,0.0),
                self.action("Reset picture",lambda:(setattr(v,"gamma",1.0),setattr(v,"brightness",0.0),v.save())),
                self.toggle("AMD fast Vulkan",v,"radv_gpl",v.save)]
    def shaders(self):
        o=self.o;v=o.video
        def choose(p):
            v.shader_path=p;v.save()
            if o.on_shader_changed:o.on_shader_changed(p)
        def set_dir(value):
            p=Path(value).expanduser()
            if not p.is_dir():raise ValueError("Folder does not exist")
            v.shader_dir=p;v.save();o.refresh_shader_list()
        ext=lambda:{".glsl",".glslp"}
        return [self.action("Disable shader",lambda:choose(None)),
                self._browse("Browse shaders",v.shader_dir,ext,choose,"Apply shader"),
                self._browse("Default shaders",Path.home()/".local/share/vyperdrive/shaders",ext,choose,"Apply shader"),
                self._browse("Home",Path.home(),ext,choose,"Apply shader"),
                self.text("Shader folder",lambda:str(v.shader_dir),set_dir),
                self.toggle("Hidden folders",o,"show_hidden_dirs"),
                self.action("Refresh shaders",o.refresh_shader_list)]
    def shader_params(self):
        o=self.o;v=o.video
        metas=o.get_shader_parameters() if v.shader_path is not None and o.get_shader_parameters else []
        def set_val(name,x):
            if o.on_shader_param_changed:o.on_shader_param_changed(name,float(x))
            v.shader_params.setdefault(str(v.shader_path),{})[name]=float(x);v.save()
        def reset():
            for m in metas:set_val(m["name"],float(m["default"]))
        return [self.action("Reset all",reset)]+[self.number(m.get("desc") or m["name"],
                lambda m=m:float(v.shader_params.get(str(v.shader_path),{}).get(m["name"],m["val"])),
                lambda x,m=m:set_val(m["name"],x),float(m["min"]),float(m["max"]),float(m.get("step",.01)),float(m["default"])) for m in metas]

    def theme(self):
        o=self.o;t=o.theme
        from .overlay import THEME_PRESETS
        def set_theme(x):t.preset=x;t.save();o.apply_theme()
        def set_attr(attr,x):setattr(t,attr,x);t.save();o.apply_theme()
        sprites=Path.home()/".local/share/vyperdrive/themes"
        return [self.choose("Theme preset",lambda:[(n,n) for n in THEME_PRESETS],lambda:t.preset,set_theme),
                self.number("Corner rounding",lambda:t.rounding,lambda x:set_attr("rounding",x),0.,10.,1.,4.),
                self.action("Widget borders",lambda:set_attr("border_size",0. if t.border_size else 1.),"ON" if t.border_size else "OFF"),
                self.toggle("Doom fire",t,"doom_fire",t.save),
                self._browse("Button sprites",sprites,lambda:{".png"},lambda p:set_attr("button_sprite_path",p),"Apply sprite"),
                self.number("Sprite corner",lambda:t.sprite_slice_px,lambda x:set_attr("sprite_slice_px",x),2,24,1),
                self.toggle("Crisp pixels",t,"pixel_art_sprites",t.save),
                self.action("Clear sprites",lambda:set_attr("button_sprite_path",None))]
    def font(self):
        f=self.o.ui.font_mgr
        def scale(x):f.font_scale=x;f.apply_scale();f.save_config()
        def fonts():return [(name,name) for name in f.available_paths if f.search_query.lower() in name.lower()]
        return [self.choose("Text scale",lambda:[(f"{round(x*100)}%",x) for x in (.85,1.,1.15,1.3,1.5)],lambda:f.font_scale,scale),
                self.text("Font search",lambda:f.search_query,lambda x:setattr(f,"search_query",x)),
                self.choose("Font family",fonts,lambda:f.font_name,lambda x:setattr(f,"_pending_font",x))]
    def network(self):
        o=self.o;n=o.net_settings
        def preset(local,remote):n.udp_local=local;n.udp_remote=remote;n.save()
        items=[self.text("Local bind",lambda:n.udp_local,lambda x:(setattr(n,"udp_local",x),n.save())),
               self.text("Remote peer",lambda:n.udp_remote,lambda x:(setattr(n,"udp_remote",x),n.save())),
               self.text("System folder",lambda:n.system_dir_override,lambda x:(setattr(n,"system_dir_override",x),n.save())),
               self.action("Preset P1",lambda:preset("127.0.0.1:9999","127.0.0.1:9998")),
               self.action("Preset P2",lambda:preset("127.0.0.1:9998","127.0.0.1:9999")),
               self.action("US-East hub",lambda:preset("0.0.0.0:9938","us-east-1.lan.xemu.app:9938")),
               self.action("XLink Kai",lambda:preset("0.0.0.0:9999","127.0.0.1:1337"))]
        if o.on_launch_p2_instance:items.append(self.action("Second instance",lambda:self.confirm("Launch instance?",o.on_launch_p2_instance)))
        if o.net_host:
            items.extend([self.toggle("Force TURN relays",o.net_host,"force_relays"),self.action("Copy host PUID",lambda:sdl2.SDL_SetClipboardText(o.net_host.stats.get("local_puid","").encode())),self.status("Connection","Connected" if o.net_host.stats.get("connected") else "Waiting")])
        else:items.append(self.status("VyperSync","Netplay host unavailable"))
        return items

    def debug(self):
        o=self.o;ok=o._is_debug_core_supported()
        opts=[("Debugger","show_debugger_lite"),("RAM watch","show_ram_tools"),("CPU / PPU","show_cpu_vdp"),("Memory viewer","show_mem_viewer"),("Game Boy PPU","show_gb_ppu_viewer"),("Co-op scripts","show_coop_script"),("Replay","show_vxor_window"),("Python console","show_py_console"),("Code editor","show_code_editor")]
        # Menu-level inspector toggles stay radial; existing specialist viewers
        # remain available by returning to the desktop view, not as nested panels.
        def toggle_tool(label,attr):
            return [self.toggle("Enable "+label,o,attr),self.status("Tool view","Inspector enabled for desktop")]
        return [self.branch(label,lambda label=label,attr=attr:toggle_tool(label,attr),"ON" if getattr(o,attr) else "OFF") if (ok and attr!="show_gb_ppu_viewer") or (attr=="show_gb_ppu_viewer" and ok and "pyboy" in o.core_name.lower()) or attr in ("show_py_console","show_code_editor") else self.status(label,"Core unsupported") for label,attr in opts]
    def system(self):
        o=self.o
        return [self.action("Resume",lambda:self.wheel.close(resume=True)),
                self.toggle("Pause emulation",o,"paused"),
                self.action("Hard reset",lambda:self.confirm("Reset game?",o.on_reset)) if self._loaded() else self.status("Hard reset","No game loaded"),
                self.action("Power off",lambda:self.confirm("Power off?",o.on_power_off)) if self._loaded() and o.on_power_off else self.status("Power off","No game loaded"),
                self.action("Quit",lambda:self.confirm("Quit VyperDrive?",o.on_quit))]
