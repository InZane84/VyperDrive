# SPDX-License-Identifier: MIT
"""Embedded gamepad keyboard; never launches system keyboard services."""
from imgui_bundle import imgui

class ControllerKeyboard:
    ROWS = (
        tuple("1234567890"),
        tuple("qwertyuiop"),
        tuple("asdfghjkl-"),
        tuple("zxcvbnm.,'"),
        ("CAPS","SPACE","DELETE","CLEAR","DONE"),
    )
    def __init__(self,value=""):
        self.value=value[:128]
        self.row=1
        self.col=0
        self.caps=False
        self.axis_x=self.axis_y=0

    def move(self,dx=0,dy=0):
        if dy:
            self.row=(self.row+dy)%len(self.ROWS)
            self.col=min(self.col,len(self.ROWS[self.row])-1)
        if dx:self.col=(self.col+dx)%len(self.ROWS[self.row])

    def delete(self):self.value=self.value[:-1]
    def select(self):
        key=self.ROWS[self.row][self.col]
        if key=="DONE":return True
        if key=="CAPS":self.caps=not self.caps
        elif key=="DELETE":self.delete()
        elif key=="CLEAR":self.value=""
        elif len(self.value)<128:self.value+= " " if key=="SPACE" else key.upper() if self.caps else key
        return False

    def render(self,wheel):
        io=imgui.get_io();w,h=float(io.display_size.x),float(io.display_size.y)
        dl=imgui.get_foreground_draw_list();v=imgui.ImVec2
        font=imgui.get_font();base=max(1.0,imgui.get_font_size())
        col=lambda r,g,b,a=1:imgui.get_color_u32((r,g,b,a))
        accent=wheel.overlay._theme_accent();cyan=col(*accent)
        white=col(.94,.97,1);muted=col(.56,.70,.78)
        def label(text,x,y,size,color,center=True):
            width=imgui.calc_text_size(text).x*size/base
            dl.add_text(font,size,v(x-width*.5 if center else x,y-size*.5),color,text)
        dl.add_rect_filled(v(0,0),v(w,h),col(.014,.025,.043,.97))
        label("GAME LIBRARY  /  SEARCH",w*.05,h*.085,max(17,h*.025),cyan,False)
        label("Find a game",w*.5,h*.17,max(27,h*.044),white)
        text=self.value or "Enter a game title"
        if len(text)>64:text="…"+text[-63:]
        dl.add_rect_filled(v(w*.08,h*.22),v(w*.92,h*.318),col(.039,.08,.12),14)
        dl.add_rect(v(w*.08,h*.22),v(w*.92,h*.318),cyan,14,2)
        label(text+("  |" if self.value else ""),w*.5,h*.269,max(16,h*.028),white if self.value else muted)
        gridw=w*.86;left=(w-gridw)/2
        y0=h*.37;rowh=h*.086;gap=max(4,w*.006)
        for ri,row in enumerate(self.ROWS):
            kw=(gridw-gap*(len(row)-1))/len(row)
            for ci,key in enumerate(row):
                x=left+ci*(kw+gap);y=y0+ri*(rowh+gap)
                selected=(ri,ci)==(self.row,self.col)
                fill=col(*[.045+k*.36 for k in accent[:3]]) if selected else col(.045,.085,.128)
                dl.add_rect_filled(v(x,y),v(x+kw,y+rowh),fill,9)
                dl.add_rect(v(x,y),v(x+kw,y+rowh),cyan if selected else col(.11,.25,.34),9,2.2 if selected else 1)
                display=key.upper() if len(key)==1 and self.caps else key
                if key=="CAPS":display="CAPS ON" if self.caps else "CAPS"
                label(display,x+kw/2,y+rowh/2,max(16,min(h*.034,kw*.24)),white if selected else muted)
                if imgui.is_mouse_clicked(0) and x<=io.mouse_pos.x<=x+kw and y<=io.mouse_pos.y<=y+rowh:
                    self.row,self.col=ri,ci
                    if self.select():wheel.apply_game_search()
                    return
        label("D-PAD / STICK  Move    A  Type    X  Delete    Y  Caps    START  Search    B  Cancel",
              w*.5,h*.938,max(13,h*.019),muted)
