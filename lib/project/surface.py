"""Shared curses layout primitives; rendering never performs I/O beyond the terminal."""
from dataclasses import dataclass
import curses
import unicodedata


def clean(value):
    return ''.join(c if unicodedata.category(c)[0] != 'C' else ' ' for c in str(value))


def put(win, y, x, value, attr=0, width=None):
    h,w=win.getmaxyx()
    if not (0<=y<h and 0<=x<w-1): return
    available=min(w-x-1,width) if width is not None else w-x-1
    if available<=0: return
    # Count terminal cells, not Unicode code points, to prevent spilling into a neighbor.
    chars=[]; used=0
    for c in clean(value):
        size=0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in ('W','F') else 1
        if used+size>available: break
        chars.append(c); used+=size
    try: win.addstr(y,x,''.join(chars),attr)
    except curses.error: pass


@dataclass(frozen=True)
class Region:
    x: int
    width: int


def panel_widths(w,ratio):
    available=w-3
    parent=max(16,round(available*ratio[0]/sum(ratio)))
    current=max(26,round(available*ratio[1]/sum(ratio)))
    parent=min(parent,available-26-28); current=min(current,available-parent-28)
    return parent,current,available-parent-current


class LazyLabels:
    """Only format rows in the viewport; slicing never visits off-screen rows."""
    def __init__(self, items, format_row):self.items=items;self.format_row=format_row
    def __len__(self):return len(self.items)
    def __getitem__(self,index):
        if isinstance(index,slice):return [self.format_row(x) for x in self.items[index]]
        return self.format_row(self.items[index])


class Surface:
    """Common chrome and bounded list/preview primitives for every explorer level."""
    def __init__(self,screen,ratio=(1,3,4),color=lambda _:0,borders=True):
        self.screen=screen; self.h,self.w=screen.getmaxyx(); self.color=color;self.borders=borders
        self.page=max(1,self.h-7); self.top=4
        if self.w>=100:
            p,c,v=panel_widths(self.w,ratio)
            self.parent=Region(0,p); self.current=Region(p+1,c); self.preview=Region(p+c+2,v)
        elif self.w>=76:
            c=self.w//2-1; self.parent=None; self.current=Region(0,c); self.preview=Region(c+1,self.w-c-2)
        else:
            self.parent=self.preview=None; self.current=Region(0,self.w-1)
    @property
    def usable(self): return self.h>=10 and self.w>=40
    def begin(self,title,breadcrumb='',summary='',meta=''):
        self.screen.erase(); put(self.screen,0,0,title,curses.A_BOLD)
        if not self.usable:
            put(self.screen,2,0,'Terminal too small. Resize or q to quit.'); return False
        put(self.screen,1,0,breadcrumb,curses.A_BOLD); put(self.screen,2,0,summary); put(self.screen,3,0,meta)
        return True
    def boundary(self,x):
        if not self.borders:return
        for y in range(self.top,self.h-2): put(self.screen,y,x,'|')
    def list(self,region,title,labels,index,active=False,empty='No matching items'):
        if not region: return
        put(self.screen,self.top,region.x,title,curses.A_BOLD,region.width-1)
        start=max(0,min(index-self.page//2,max(0,len(labels)-self.page)))
        for i,(label,state) in enumerate(labels[start:start+self.page],start):
            attr=(curses.A_REVERSE if active else curses.A_BOLD) if i==index else 0
            put(self.screen,self.top+1+i-start,region.x,label,attr|self.color(state),region.width-1)
        if not labels: put(self.screen,self.top+1,region.x,empty,width=region.width-1)
    def content(self,region,title,lines,offset=0):
        if not region:return
        put(self.screen,self.top,region.x,title,curses.A_BOLD,region.width-1)
        for i,line in enumerate(lines[offset:offset+self.page]):
            label,state=line if isinstance(line,tuple) else (line,'')
            put(self.screen,self.top+1+i,region.x,label,self.color(state),region.width-1)
    def finish(self,notice='',keys=''):
        if self.usable:
            put(self.screen,self.h-2,0,notice); put(self.screen,self.h-1,0,keys,curses.A_REVERSE)
        self.screen.noutrefresh(); curses.doupdate()


class Dialog:
    """Shared full-screen overlay chrome, input/selection footer and clipping."""
    def __init__(self,screen,title,subtitle=''):
        self.screen=screen;self.h,self.w=screen.getmaxyx();screen.erase()
        put(screen,0,0,title,curses.A_BOLD)
        if subtitle: put(screen,1,0,subtitle)
    def finish(self,keys,status=''):
        if status: put(self.screen,self.h-2,0,status)
        put(self.screen,self.h-1,0,keys,curses.A_REVERSE)
        self.screen.noutrefresh();curses.doupdate()
