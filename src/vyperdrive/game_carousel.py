# SPDX-License-Identifier: MIT
"""Animated couch library; local artwork only."""
from __future__ import annotations
import math
import time
from collections import OrderedDict
from imgui_bundle import imgui

class GameCarousel:
    def __init__(self):
        self.position=0.0
        self.target=0.0
        self.last_time=time.monotonic()
        self.signature=()
        self._items_ref=None
        self._empty=[]
        self._wrap_cache=OrderedDict()

    def reset(self,items,selected=0):
        self.signature=tuple(i.label for i in items)
        self._items_ref=items
        self.position=self.target=float(selected)
        self.last_time=time.monotonic()

    def move(self,items,delta):
        if not items:return 0
        self.target+=delta
        return int(self.target)%len(items)

    def render(self,wheel,page,rom_name,fps):
        items=page.items if page.items and page.items[0].action is not None else self._empty
        io=imgui.get_io();w,h=float(io.display_size.x),float(io.display_size.y)
        dl=imgui.get_foreground_draw_list();v=imgui.ImVec2
        font=imgui.get_font();base=max(1.0,imgui.get_font_size())
        col=lambda r,g,b,a=1:imgui.get_color_u32((r,g,b,a))
        accent=wheel.overlay._theme_accent()
        cyan=col(*accent);white=col(.94,.97,1);muted=col(.55,.69,.76)
        now=time.monotonic();dt=min(.05,max(0,now-self.last_time));self.last_time=now
        # Page.refresh() replaces the list. Do not walk an 18,000+ entry
        # catalog on every rendered frame just to check whether it changed.
        if items is not self._items_ref:self.reset(items,page.selected if items else 0)
        self.position+=(self.target-self.position)*(1-math.exp(-13*dt))
        if abs(self.target-self.position)<.002:self.position=self.target
        def label(text,x,y,size,color,center=True):
            width=imgui.calc_text_size(text).x*size/base
            dl.add_text(font,size,v(x-width*.5 if center else x,y-size*.5),color,text)
        def wrapped(text,x,y,size,width,color,max_lines=2):
            # CJK-safe actual glyph measurement, memoized with a bounded
            # cache keyed by font and pixel width in current font units.
            fontmgr=wheel.overlay.ui.font_mgr
            limit=max(1,int(width*base/size))
            key=(fontmgr.font_name,round(base,3),limit,str(text),max_lines)
            lines=self._wrap_cache.get(key)
            if lines is None:
                remaining=str(text);rows=[]
                while remaining and len(rows)<max_lines:
                    if imgui.calc_text_size(remaining).x<=limit:
                        rows.append(remaining);remaining="";break
                    lo,hi=1,len(remaining)
                    suffix="..." if len(rows)==max_lines-1 else ""
                    while lo<hi:
                        mid=(lo+hi+1)//2
                        if imgui.calc_text_size(remaining[:mid]+suffix).x<=limit:lo=mid
                        else:hi=mid-1
                    rows.append(remaining[:lo].rstrip()+suffix)
                    remaining=remaining[lo:].lstrip()
                lines=tuple(rows or [""])
                self._wrap_cache[key]=lines
                if len(self._wrap_cache)>512:self._wrap_cache.popitem(last=False)
            else:self._wrap_cache.move_to_end(key)
            for j,line in enumerate(lines):label(line,x,y+j*size*1.12,size,color)
        dl.add_rect_filled(v(0,0),v(w,h),col(.010,.019,.032,.98))
        dl.add_rect_filled(v(0,0),v(w,h*.16),col(.025,.047,.07))
        dl.add_line(v(0,h*.16),v(w,h*.16),col(.11,.29,.39),1.7)
        label("V Y P E R D R I V E",w*.045,h*.041,max(14,h*.023),muted,False)
        view=getattr(wheel.catalog,"library_view","All Games") if not wheel.catalog.custom_folder else "All Games"
        label("GAME LIBRARY" if view=="All Games" else view.upper(),w*.045,h*.112,max(22,h*.032),white,False)
        console="Folder" if wheel.catalog.custom_folder or wheel.catalog.library is None else wheel.catalog.library_filter
        label("LT   <   "+console.upper()+"   >   RT",w*.49,h*.045,max(13,h*.021),cyan)
        search=wheel.game_search
        label(f"{len(items)} GAME{'S' if len(items)!=1 else ''}  |  "+("SEARCH: "+search[:36] if search else "ALL TITLES"),
              w*.69,h*.109,max(12,h*.016),cyan)
        label(wheel.overlay._art_categories[wheel.overlay._art_category_idx][0].upper(),w*.87,h*.045,max(11,h*.015),muted)
        cx=w*.5;baseline=h*.49
        dl.add_line(v(w*.04,h*.775),v(w*.96,h*.775),col(.07,.16,.23),1.5)
        if not items:
            label("No games found",cx,h*.49,max(25,h*.045),white)
            hint=("Pin games with L3 in the library." if view=="Favorites" else
                  "Launch a game to add it to your history." if view=="Recently Played" else
                  "Choose a folder or change the search.")
            label(hint,cx,h*.56,max(12,h*.019),muted)
        else:
            spacing=w*.205
            full_h=h*.49
            near={}
            middle=math.floor(self.position)
            for idx in range(middle-4,middle+5):
                mod=idx%len(items);off=idx-self.position
                if mod not in near or abs(off)<abs(near[mod]):near[mod]=off
            for mod,offset in sorted(near.items(),key=lambda p:abs(p[1]),reverse=True):
                dist=abs(offset)
                if dist>3.0:continue
                scale=max(.30,1-.19*dist-.025*dist*dist)
                card_h=full_h*scale;card_w=card_h*.69
                x=cx+offset*spacing
                # The belt descends at the edges and rises into the focused center.
                y=baseline+h*.073*(dist**1.56)
                alpha=max(0,min(1,(3.1-dist)/.85))
                edge1=x-card_w/2;edge2=x+card_w/2
                top=y-card_h/2;bottom=y+card_h/2
                if edge2<0 or edge1>w:continue
                active=mod==page.selected
                dl.add_rect_filled(v(edge1+10*scale,top+12*scale),v(edge2+10*scale,bottom+12*scale),col(0,0,0,.48*alpha),12)
                if active:
                    for k in range(3,0,-1):
                        dl.add_rect(v(edge1-k*4,top-k*4),v(edge2+k*4,bottom+k*4),col(*accent[:3],.08*alpha),12,3)
                dl.add_rect_filled(v(edge1,top),v(edge2,bottom),col(.045,.080,.12,.96*alpha),8)
                item=items[mod];tex=None
                try:
                    art=item.preview() if item.preview else None
                    if art:tex=wheel.overlay.ui.load_image_texture(art)
                except (OSError,ValueError,RuntimeError):pass
                if tex:
                    tid,iw,ih=tex
                    factor=min((card_w-8)/max(1,iw),(card_h-8)/max(1,ih))
                    iw,ih=iw*factor,ih*factor
                    dl.add_image(imgui.ImTextureRef(tid),v(x-iw/2,y-ih/2),v(x+iw/2,y+ih/2),col=col(1,1,1,alpha))
                else:
                    icon_y=y-card_h*.15;iw=card_w*.38;ih=iw*.55
                    dl.add_rect(v(x-iw/2,icon_y-ih/2),v(x+iw/2,icon_y+ih/2),col(.25,.48,.59,alpha),ih*.32,2)
                    dl.add_line(v(x-iw*.30,icon_y),v(x-iw*.11,icon_y),col(.34,.59,.68,alpha),2)
                    dl.add_line(v(x-iw*.205,icon_y-ih*.20),v(x-iw*.205,icon_y+ih*.20),col(.34,.59,.68,alpha),2)
                    dl.add_circle_filled(v(x+iw*.19,icon_y-ih*.12),max(2,3*scale),col(.34,.59,.68,alpha))
                    dl.add_circle_filled(v(x+iw*.29,icon_y+ih*.12),max(2,3*scale),col(.34,.59,.68,alpha))
                    wrapped("NO ARTWORK FOUND",x,y+card_h*.07,max(12,h*.024*scale),card_w*.86,col(.52,.66,.74,alpha))
                dl.add_rect(v(edge1,top),v(edge2,bottom),cyan if active else col(.19,.32,.39,alpha),8,2.8 if active else 1.2)
                wrapped(item.label,x,bottom+max(14,h*.025*scale),max(13,h*.030*scale),card_w*1.3,white if active else col(.62,.74,.81,alpha))
                if active:dl.add_circle_filled(v(x,bottom+max(45,h*.072)),4,cyan,16)
            label("‹",w*.04,h*.50,max(24,h*.056),muted);label("›",w*.96,h*.50,max(24,h*.056),muted)
            label(f"{page.selected+1:02d} / {len(items):02d}",cx,h*.875,max(13,h*.018),cyan)
        if items:
            item=items[page.selected]
            label(item.detail+("  |  FAVORITE" if getattr(item,"favorite",False) else ""),w*.5,h*.84,max(12,h*.016),muted)
        if wheel.notice:
            label(wheel.notice[:110],w*.5,h*.899,max(12,h*.018),col(1,.72,.43))
        dl.add_rect_filled(v(w*.03,h*.916),v(w*.97,h*.979),col(.025,.065,.105),11)
        for x,t in [(w*.13,"STICK / D-PAD   Scroll"),(w*.32,"A   Launch"),(w*.43,"B   Back"),(w*.54,"Y   Search"),(w*.66,"L3 Favorite" if wheel.catalog.library is not None and not wheel.catalog.custom_folder else ""),(w*.85,"X Options / R3 Quit")]:
            label(t,x,h*.947,max(11,h*.017),cyan if t.startswith("A") else white)
