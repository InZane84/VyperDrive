# SPDX-License-Identifier: MIT
"""Nested couch UI: one radial page for each menu level, no desktop panels."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import time
import textwrap
from typing import Callable

from imgui_bundle import imgui
import sdl2

from .controller_menu import ControllerCatalog, Entry
from .game_carousel import GameCarousel
from .controller_keyboard import ControllerKeyboard

MENUS = ("Games","Cores","Saves","Controls","Video","Theme","Font","Network","Debug","System")
SECTORS=10

def showcase_active(wheel,width,height):
    """The untouched animated idle splash gets its own area on wide displays."""
    if not wheel.active or wheel.page is None or wheel.page.kind!="wheel":return False
    core=getattr(wheel.overlay,"core",None)
    return not (core is not None and core.game_loaded) and width>=height*1.32

def showcase_rect(width,height,aspect):
    bx,by,bw,bh=int(width*.018),int(height*.145),int(width*.545),int(height*.755)
    if bw/max(1,bh)>aspect:
        h=bh;w=round(h*aspect)
    else:
        w=bw;h=round(w/max(.01,aspect))
    return bx+(bw-w)//2,by+(bh-h)//2,w,h

def _angle_index(x:float,y:float,count:int=SECTORS)->int:
    step=math.tau/max(1,count)
    return int(math.floor((math.atan2(y,x)+math.pi/2+step/2)/step))%max(1,count)

@dataclass
class Page:
    title: str
    provider: Callable[[],list[Entry]]
    tip: Callable[[],str]|None=None
    cancel: Callable[[],None]|None=None
    preview: Callable|None=None
    kind: str="wheel"
    selected: int=0
    items: list[Entry]=field(default_factory=list)

    def refresh(self):
        self.items=self.provider() or [Entry("No options","Return with B")]
        self.selected=max(0,min(self.selected,len(self.items)-1))

class ControllerWheel:
    def __init__(self,overlay):
        self.overlay=overlay
        self.active=False
        self.connected=0
        self.stack:list[Page]=[]
        self.catalog=ControllerCatalog(self)
        self.x=self.y=0
        self._old_visible=True
        self.transition=time.monotonic()
        self.refresh_periodic=False
        self.last_refresh=0.0
        self.notice=""
        self._legacy_token=None
        self._error_token=None
        self.game_search=""
        self.carousel=GameCarousel()
        self.gallery_hold=0
        self.gallery_repeat_at=0.0
        self.keyboard=None
        self.trigger_held={}

    @property
    def page(self):return self.stack[-1] if self.stack else None
    @property
    def selected(self):return self.page.selected if self.page else 0
    @selected.setter
    def selected(self,value):
        if self.page:self.page.selected=max(0,min(int(value),len(self.page.items)-1))
    @property
    def section(self):return self.page.title if len(self.stack)>1 else None
    @property
    def depth(self):return len(self.stack)
    @property
    def labels(self):return [e.label for e in self.page.items] if self.page else []

    def connection_changed(self,count:int,*,idle:bool=False)->None:
        was=self.connected;self.connected=count
        if count==0 and was:self.close(desktop=True)
        elif count and not was and idle:self.open()

    def open(self):
        if not self.active:self._old_visible=self.overlay.visible
        self.active=True
        self.overlay.visible=False
        self.overlay.listening_for=None
        self.overlay.native_listening_for=None
        self.stack.clear()
        self.x=self.y=0
        self.refresh_periodic=False
        self.push("Controller Hub",self.catalog.root)

    def close(self,*,desktop=False,resume=False):
        if self.active:
            self.overlay.visible=True if desktop else (False if resume else self._old_visible)
        # Do not leave a pending legacy prompt accidentally assigned.
        self.overlay.listening_for=None
        self.overlay.native_listening_for=None
        self.active=False
        self.stack.clear()
        self.refresh_periodic=False
        self.gallery_hold=0
        self.notice=""

    def push(self,title,provider,*,tip=None,cancel=None,preview=None,kind="wheel"):
        page=Page(title,provider,tip,cancel,preview,kind)
        try:page.refresh()
        except (OSError,ValueError,RuntimeError) as exc:
            page.items=[Entry("Unavailable",str(exc))]
        self.stack.append(page)
        self.transition=time.monotonic()

    def open_games(self):
        self.overlay.refresh_rom_list()
        self.push("Games",self.catalog.game_entries,kind="carousel")
        self.carousel.reset(self.page.items,self.page.selected)
        self.gallery_hold=0

    def open_game_search(self):
        self.gallery_hold=0
        self.keyboard=ControllerKeyboard(self.game_search)
        self.push("Search games",lambda:[Entry("Keyboard")],kind="keyboard",cancel=lambda:setattr(self,"keyboard",None))

    def apply_game_search(self):
        if self.keyboard is None:return
        self.game_search=self.keyboard.value
        self.keyboard=None
        self.back(cancel=False)
        self.return_to_gallery()

    def return_to_gallery(self):
        while self.page and self.page.kind!="carousel" and len(self.stack)>1:
            self.stack.pop()
        if self.page and self.page.kind=="carousel":
            self.page.selected=0
            self.page.refresh()
            self.carousel.reset(self.page.items,self.page.selected)
        self.gallery_hold=0

    def back(self,*,cancel=True):
        if len(self.stack)>1:
            old=self.stack.pop()
            if cancel and old.cancel:old.cancel()
            try:self.page.refresh()
            except (OSError,ValueError,RuntimeError) as exc:self.notice=str(exc)
            if self.page.kind=="carousel":
                self.carousel.reset(self.page.items,self.page.selected)
            self.gallery_hold=0
            self.transition=time.monotonic()
        else:self.close(resume=True)

    def move(self,delta):
        if self.page:
            if self.page.kind=="carousel":
                if self.page.items[0].action:
                    self.page.selected=self.carousel.move(self.page.items,delta)
            else:self.page.selected=(self.page.selected+delta)%len(self.page.items)
            self.transition=time.monotonic()

    def page_move(self,delta):
        if self.page:
            if self.page.kind=="carousel":
                self.move(delta*5)
                return
            n=len(self.page.items)
            pages=(n+SECTORS-1)//SECTORS
            dst=((self.selected//SECTORS)+delta)%pages
            self.page.selected=dst*SECTORS
            self.transition=time.monotonic()

    def select(self):
        if not self.page:return
        old=self.page;entry=old.items[old.selected]
        if not entry.action:
            self.notice=entry.detail or "Not available"
            return
        try:
            self.notice=""
            entry.action()
            if self.active and self.page is old:old.refresh()
        except (OSError,ValueError,RuntimeError,AttributeError) as exc:
            self.notice=f"Could not complete: {exc}"

    def button(self,button,down):
        if button==sdl2.SDL_CONTROLLER_BUTTON_GUIDE:
            if down:
                if self.active:self.close(resume=True)
                else:self.open()
            return True
        if not self.active:return False
        if down and button==sdl2.SDL_CONTROLLER_BUTTON_RIGHTSTICK:
            if self.page and self.page.title!="Quit emulator?":
                self.gallery_hold=0
                self.push("Quit emulator?",lambda:[
                    Entry("Cancel","Keep VyperDrive open",self.back),
                    Entry("Quit emulator","Save SRAM and exit VyperDrive",self.overlay.on_quit)])
            return True
        if self.page and self.page.kind=="keyboard":
            if down and self.keyboard:
                kb=self.keyboard
                if button==sdl2.SDL_CONTROLLER_BUTTON_B: self.back()
                elif button==sdl2.SDL_CONTROLLER_BUTTON_A:
                    if kb.select():self.apply_game_search()
                elif button==sdl2.SDL_CONTROLLER_BUTTON_X:kb.delete()
                elif button==sdl2.SDL_CONTROLLER_BUTTON_Y:kb.caps=not kb.caps
                elif button==sdl2.SDL_CONTROLLER_BUTTON_START:self.apply_game_search()
                elif button==sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT:kb.move(dx=1)
                elif button==sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT:kb.move(dx=-1)
                elif button==sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP:kb.move(dy=-1)
                elif button==sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN:kb.move(dy=1)
            return True
        if down and button==sdl2.SDL_CONTROLLER_BUTTON_LEFTSTICK:
            if self.page and self.page.kind=="carousel":
                self.gallery_hold=0;self.catalog.toggle_selected_favorite()
            elif self.depth==1 and self.catalog._loaded():
                self.push("Quick saves",self.catalog.saves)
            return True
        if self.page and self.page.kind=="carousel":
            if button in (sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT,sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT):
                if down:
                    self.gallery_hold=1 if button==sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT else -1
                    self.gallery_repeat_at=time.monotonic()+.38
                    self.move(self.gallery_hold)
                else:self.gallery_hold=0
                return True
            if down and button==sdl2.SDL_CONTROLLER_BUTTON_Y:
                self.gallery_hold=0;self.catalog.search_games();return True
            if down and button==sdl2.SDL_CONTROLLER_BUTTON_X:
                self.gallery_hold=0;self.push("Library options",self.catalog.library_options);return True
        if not down:return True
        if button in (sdl2.SDL_CONTROLLER_BUTTON_B,sdl2.SDL_CONTROLLER_BUTTON_BACK):self.back()
        elif button==sdl2.SDL_CONTROLLER_BUTTON_A:self.select()
        elif button in (sdl2.SDL_CONTROLLER_BUTTON_DPAD_RIGHT,sdl2.SDL_CONTROLLER_BUTTON_DPAD_DOWN):self.move(1)
        elif button in (sdl2.SDL_CONTROLLER_BUTTON_DPAD_LEFT,sdl2.SDL_CONTROLLER_BUTTON_DPAD_UP):self.move(-1)
        elif button==sdl2.SDL_CONTROLLER_BUTTON_LEFTSHOULDER:self.page_move(-1)
        elif button==sdl2.SDL_CONTROLLER_BUTTON_RIGHTSHOULDER:self.page_move(1)
        elif button==sdl2.SDL_CONTROLLER_BUTTON_Y and self.depth==1:self.close(desktop=True)
        return True

    def axis(self,axis,value):
        if axis in (sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT,sdl2.SDL_CONTROLLER_AXIS_TRIGGERRIGHT):
            held=self.trigger_held.get(axis,False)
            if value<=8000:self.trigger_held[axis]=False
            elif value>=17000 and not held:
                self.trigger_held[axis]=True
                if self.active and self.page and self.page.kind=="carousel":
                    self.catalog.cycle_console(-1 if axis==sdl2.SDL_CONTROLLER_AXIS_TRIGGERLEFT else 1)
            return self.active
        if not self.active:return False
        if self.page and self.page.kind=="keyboard" and self.keyboard:
            kb=self.keyboard
            direction=1 if value>17000 else -1 if value<-17000 else 0
            if axis==sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                if direction and direction!=kb.axis_x:kb.move(dx=direction)
                kb.axis_x=direction
            elif axis==sdl2.SDL_CONTROLLER_AXIS_LEFTY:
                if direction and direction!=kb.axis_y:kb.move(dy=direction)
                kb.axis_y=direction
            return True
        if self.page and self.page.kind=="carousel":
            if axis==sdl2.SDL_CONTROLLER_AXIS_LEFTX:
                direction=1 if value>17000 else -1 if value<-17000 else 0
                if direction!=self.gallery_hold:
                    self.gallery_hold=direction
                    self.gallery_repeat_at=time.monotonic()+.38
                    if direction:self.move(direction)
            return True
        if axis==sdl2.SDL_CONTROLLER_AXIS_LEFTX:self.x=value
        elif axis==sdl2.SDL_CONTROLLER_AXIS_LEFTY:self.y=value
        if self.page and math.hypot(self.x,self.y)>15000:
            start=(self.selected//SECTORS)*SECTORS
            n=min(SECTORS,len(self.page.items)-start)
            selected=start+_angle_index(self.x,self.y,n)
            if selected!=self.selected:
                self.selected=selected;self.transition=time.monotonic()
        return True

    def key(self,key,down):
        if key==sdl2.SDLK_F1:
            if down:
                if self.active:self.close(resume=True)
                else:self.open()
            return True
        if not self.active:return False
        if self.page and self.page.kind=="keyboard" and self.keyboard:
            if down:
                kb=self.keyboard
                if key==sdl2.SDLK_ESCAPE:self.back()
                elif key==sdl2.SDLK_RETURN:self.apply_game_search()
                elif key==sdl2.SDLK_BACKSPACE:kb.delete()
                elif key==sdl2.SDLK_LEFT:kb.move(dx=-1)
                elif key==sdl2.SDLK_RIGHT:kb.move(dx=1)
                elif key==sdl2.SDLK_UP:kb.move(dy=-1)
                elif key==sdl2.SDLK_DOWN:kb.move(dy=1)
                elif 32<=key<=126 and len(kb.value)<128:kb.value+=chr(key)
            return True
        if down:
            if key==sdl2.SDLK_ESCAPE:self.back()
            elif key in (sdl2.SDLK_RIGHT,sdl2.SDLK_DOWN):self.move(1)
            elif key in (sdl2.SDLK_LEFT,sdl2.SDLK_UP):self.move(-1)
            elif key==sdl2.SDLK_RETURN:self.select()
            elif self.page and self.page.kind=="carousel" and key==sdl2.SDLK_SLASH:self.catalog.search_games()
            elif self.page and self.page.kind=="carousel" and key==sdl2.SDLK_x:self.push("Library options",self.catalog.library_options)
            elif self.page and self.page.kind=="carousel" and key==sdl2.SDLK_f:self.catalog.toggle_selected_favorite()
            elif self.page and self.page.kind=="carousel" and key==sdl2.SDLK_LEFTBRACKET:self.catalog.cycle_console(-1)
            elif self.page and self.page.kind=="carousel" and key==sdl2.SDLK_RIGHTBRACKET:self.catalog.cycle_console(1)
            elif key==sdl2.SDLK_PAGEUP:self.page_move(-1)
            elif key==sdl2.SDLK_PAGEDOWN:self.page_move(1)
        return True

    def _sync_prompts(self):
        o=self.overlay
        prompt=getattr(o,"legacy_save_prompt",None)
        if prompt is not None and self._legacy_token is not prompt:
            self._legacy_token=prompt
            legacy,target,decide,can_fresh=prompt
            def answer(action):
                o.legacy_save_prompt=None
                self._legacy_token=None
                if self.page and self.page.title=="Legacy save":self.back(cancel=False)
                decide(action)
            def cancel():
                o.legacy_save_prompt=None;self._legacy_token=None;decide("cancel")
            self.push("Legacy save",lambda:[
                Entry("Import save","Confirm this save belongs to this game",lambda:answer("import")),
                *([Entry("Start fresh","Keep original legacy file",lambda:answer("fresh"))] if can_fresh else []),
                Entry("Cancel","Do not change any file",lambda:answer("cancel"))],
                tip=lambda:"Confirm ownership before importing: "+legacy.name,cancel=cancel)
        msg=getattr(o,"load_error","")
        if msg and msg!=self._error_token:
            self._error_token=msg
            def dismiss():
                o.load_error="";self._error_token=None
            self.push("Could not load",lambda:[Entry("Dismiss",msg,lambda:(dismiss(),self.back(cancel=False)))],
                      tip=lambda:msg,cancel=dismiss)

    def render(self,rom_name,fps):
        if not self.active:return
        self._sync_prompts()
        page=self.page
        if not page:return
        now=time.monotonic()
        if page.kind=="keyboard":
            if self.keyboard:self.keyboard.render(self)
            return
        if page.kind=="carousel":
            if self.gallery_hold and now>=self.gallery_repeat_at:
                self.move(self.gallery_hold);self.gallery_repeat_at=now+.14
            self.carousel.render(self,page,rom_name,fps)
            return
        if self.refresh_periodic and now-self.last_refresh>.75:
            try:page.refresh()
            except (OSError,ValueError,RuntimeError):pass
            self.last_refresh=now
        io=imgui.get_io();w,h=float(io.display_size.x),float(io.display_size.y)
        showcase=showcase_active(self,w,h)
        cx,cy=(w*.778,h*.52) if showcase else (w*.5,h*.51)
        blend=min(1,max(0,(now-self.transition)/.18))
        # A subtle expansion and glow marks entering a page / changing selection.
        ease=1-(1-blend)**3
        radius=min(h*.35,w*(.205 if showcase else .36))*(0.985+0.015*ease)
        inner=radius*.43
        font=imgui.get_font();base=max(1.0,imgui.get_font_size())
        dl=imgui.get_foreground_draw_list();v=imgui.ImVec2
        col=lambda r,g,b,a=1:imgui.get_color_u32((r,g,b,a))
        accent=getattr(self.overlay,"_theme_accent",lambda:(.17,.84,.98,1.0))()
        cyan=col(*accent);white=col(.95,.98,1);muted=col(.50,.67,.76)
        def label(txt,x,y,size,color,center=True):
            size=max(8,size)
            width=imgui.calc_text_size(txt).x*size/base
            dl.add_text(font,size,v(x-width*.5 if center else x,y-size*.5),color,txt)
        def lines(text,x,y,size,max_chars,color):
            rows=textwrap.wrap(str(text),max_chars,break_long_words=True,break_on_hyphens=True)[:3] or [""]
            for j,row in enumerate(rows):
                label(row,x,y+(j-(len(rows)-1)/2)*size*1.16,size,color)
        def p(rad,angle):return v(cx+rad*math.cos(angle),cy+rad*math.sin(angle))
        first=(self.selected//SECTORS)*SECTORS
        items=page.items[first:first+SECTORS]
        count=len(items);step=math.tau/count
        mx,my=io.mouse_pos.x-cx,io.mouse_pos.y-cy
        if inner<=math.hypot(mx,my)<=radius and imgui.is_mouse_clicked(0):
            self.selected=first+_angle_index(mx,my,count)
            self.select()
            return
        if showcase:
            dl.add_rect_filled(v(w*.57,h*.135),v(w,h*.917),col(.012,.023,.04,.98))
            dl.add_line(v(w*.57,h*.16),v(w*.57,h*.9),col(.12,.29,.38),1.5)
            label("ORIGINAL PROJECT ARTWORK",w*.29,h*.893,max(11,h*.014),muted)
        else:
            dl.add_rect_filled(v(0,0),v(w,h),col(.012,.023,.04,.94))
        dl.add_rect_filled(v(0,0),v(w,h*.135),col(.025,.046,.07,.99))
        dl.add_line(v(0,h*.135),v(w,h*.135),col(.12,.29,.38),1.5)
        label("V Y P E R D R I V E",w*.04,h*.043,max(15,h*.024),white,False)
        label("  /  ".join(p.title.upper() for p in self.stack)[-80:],w*.04,h*.089,max(13,h*.019),cyan,False)
        status=f"{self.connected} CONTROLLER{'S' if self.connected!=1 else ''}" if self.connected else "KEYBOARD"
        label(status,w*.87,h*.041,max(11,h*.015),muted)
        dl.add_circle_filled(v(cx,cy),radius+13,col(.025,.060,.09),128)
        dl.add_circle(v(cx,cy),radius+13,col(.13,.32,.40),128,1.5)
        for i,e in enumerate(items):
            angle=-math.pi/2+i*step
            selected=i+first==self.selected
            gap=min(.026,step*.07)
            a,b=angle-step/2+gap,angle+step/2-gap
            fill=col(*[0.035+channel*(.30+.09*ease) for channel in accent[:3]]) if selected else col(.047,.095,.14)
            if e.action is None and not selected:fill=col(.032,.052,.075)
            edge=cyan if selected else col(.11,.23,.30)
            seg=max(24,int(180/count))
            angles=[a+(b-a)*j/seg for j in range(seg+1)]
            polygon=[p(radius,theta) for theta in angles]+[p(inner,theta) for theta in reversed(angles)]
            dl.add_concave_poly_filled(polygon,fill)
            dl.add_polyline(polygon,edge,2.3 if selected else 1.0,imgui.ImDrawFlags_.closed)
            pos=p(radius*.72,angle)
            # Cap labels at two/three short rows; complete text lives in center.
            max_chars=max(7,min(15,int(38/count*3)))
            lines(e.label,pos.x,pos.y,max(12,radius*.066),max_chars,white if selected else muted if not e.action else col(.77,.88,.94))
            if e.detail in ("ON","OFF","SELECTED"):
                pt=p(radius*.88,angle)
                dl.add_circle_filled(v(pt.x,pt.y),4,cyan if e.detail!="OFF" else col(.31,.39,.44),20)
            if e.branch and count>=3:
                pt=p(radius*.91,angle)
                label(">",pt.x,pt.y,max(11,radius*.039),cyan if selected else muted)
            if selected:
                pt=p(radius+7,angle);dl.add_circle_filled(pt,5,cyan,18)
        dl.add_circle_filled(v(cx,cy),inner-3,col(.025,.055,.08),96)
        dl.add_circle(v(cx,cy),inner-3,col(.13,.35,.43),96,2)
        current=page.items[self.selected]
        label(f"{self.selected+1:02d} / {len(page.items):02d}",cx,cy-inner*.62,max(11,radius*.044),muted)
        preview=None
        try:
            finder=current.preview or page.preview
            art=finder() if finder else None
            if art:preview=self.overlay.ui.load_image_texture(art)
        except (OSError,ValueError,RuntimeError):pass
        if preview:
            tid,iw,ih=preview
            scale=min(inner*.92/max(1,iw),inner*.90/max(1,ih))
            iw,ih=iw*scale,ih*scale
            dl.add_image(imgui.ImTextureRef(tid),v(cx-iw/2,cy-ih/2),v(cx+iw/2,cy+ih/2))
            lines(current.label,cx,cy+inner*.60,max(10,radius*.040),25,white)
        else:
            lines(current.label.upper(),cx,cy-inner*.17,max(15,radius*.083),max(10,int(inner/(radius*.083*.39))),white)
            lines(current.detail or ("Open wheel" if current.branch else "Select option" if current.action else "Unavailable"),cx,cy+inner*.34,max(12,radius*.049),26,cyan)
        label("OPEN WHEEL" if current.branch else "A  SELECT" if current.action else "UNAVAILABLE",cx,cy+inner*.80,max(9,radius*.036),muted)
        tip=next((p.tip for p in reversed(self.stack) if p.tip is not None),None)
        status=self.notice or (tip() if tip else "")
        if status:
            lines(status,cx,h*.865,max(11,h*.016),50 if showcase else 100,cyan)
        if len(page.items)>SECTORS:
            label(f"PAGE {first//SECTORS+1} / {(len(page.items)+SECTORS-1)//SECTORS}  •  LB / RB",cx,h*.885,max(12,h*.016),muted)
        dl.add_rect_filled(v(w*.035,h*.917),v(w*.965,h*.979),col(.025,.065,.1),11)
        label("STICK / D-PAD   Scroll",w*.17,h*.948,max(11,h*.016),white)
        label("A   Select",w*.38,h*.948,max(11,h*.016),cyan)
        label("B   Back" if self.depth>1 else "B   Resume",w*.55,h*.948,max(11,h*.016),white)
        label("L3   Quick saves" if self.depth==1 and self.catalog._loaded() else "LB / RB   Page",w*.72,h*.948,max(11,h*.016),white)
        label("Y   Desktop" if self.depth==1 else f"LEVEL {self.depth}",w*.89,h*.948,max(11,h*.016),muted)
