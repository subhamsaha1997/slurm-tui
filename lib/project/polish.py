"""Bounded navigation history and opt-in SSH clipboard transport."""
import base64
from model import require

class LocationHistory:
    def __init__(self, limit=100):
        self.limit=limit;self.items=[];self.index=-1
    def visit(self, location):
        if self.index>=0 and self.items[self.index]==location:return
        self.items=(self.items[:self.index+1]+[location])[-self.limit:];self.index=len(self.items)-1
    def move(self, delta):
        index=self.index+delta
        if 0<=index<len(self.items):self.index=index;return self.items[index]
        return None

def clipboard_sequence(value):
    data=value.encode('utf-8');require(len(data)<=8192,'Clipboard payload exceeds 8 KiB')
    return '\x1b]52;c;'+base64.b64encode(data).decode('ascii')+'\x07'
