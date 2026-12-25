"""The window pictures of the guides: python bau/bilder.py <de|en> <folder>   (needs Pillow, run it once per language)

Example values on an invisible desktop: nothing of the user is read, no bridge and no Rekordbox is started. The version
number is left out, so that the pictures stay right until the window itself changes."""
import ctypes as C, os, shutil, sys, tempfile
from ctypes import wintypes as W
from pathlib import Path
u=C.WinDLL('user32',use_last_error=True); g=C.WinDLL('gdi32')
u.CreateDesktopW.restype=C.c_void_p; u.CreateDesktopW.argtypes=[C.c_wchar_p,C.c_void_p,C.c_void_p,C.c_uint,C.c_uint,C.c_void_p]; u.SetThreadDesktop.argtypes=[C.c_void_p]
d=u.CreateDesktopW('rjshots',None,None,0,0x01FF,None); assert d and u.SetThreadDesktop(d)
lang,out=sys.argv[1],Path(sys.argv[2]); os.environ['REKORDJOG_LANG']=lang
ROOT=str(Path(__file__).resolve().parents[1]); sys.path[:0]=[ROOT]
import tkinter as tk
from types import SimpleNamespace as NS
from PIL import Image
from rekordjog500 import fenster, einrichtung, widgets as w, settings as sf
from rekordjog500.einrichtung import Check
from rekordjog500.system_status import RekordboxState
from rekordjog500.texte import set_language,t
fenster.enable_dpi_awareness(); set_language(lang)
root=tk.Tk(); root.withdraw()
sys.path.insert(0,ROOT+r'\bau'); from bau_symbol import icon
ip=Path(tempfile.mkdtemp(prefix='bilder-'))/'window.ico'; ip.write_bytes(icon()); fenster.set_icon(root,ip)
class Bridge:
    alive=False
    def __init__(s,l,e): pass
    def start(s): s.alive=True
    def stop(s,timeout=0): s.alive=False
    request_stop=stop
checks=[Check("hercules_driver","ok","setup.hercules_driver.ok"),Check("driver","ok","setup.driver.ok"),Check("hercules","ok","setup.hercules.ok"),Check("rekordbox","ok","setup.rekordbox.ok",(("version","7.3.0"),)),Check("mapping","ok","setup.mapping.ok")]
missing=[*checks[:4],Check("mapping","missing","setup.mapping.missing")]
exe=Path(r"C:\Program Files\rekordbox\rekordbox 7.3.0\rekordbox.exe")
tmp=Path(tempfile.mkdtemp(prefix='bilder-')); state={'c':checks}
p=tmp/'settings.json'; sf.save(sf.Settings(setup_seen=True),p)
app=fenster.App(root,bridge_factory=Bridge,settings_path=p,start_status_thread=False,rekordbox_check=lambda:False,opener=lambda *_:None,launcher=lambda *_:None,
  installs=[("7.3.0",exe)],setup_check=lambda:state['c'],driver_probe=lambda:True,tray_factory=lambda *a:None,copier=lambda x:None,
  autostart_api=NS(is_set=lambda:False,enable=lambda:None,disable=lambda:None),driver_hint=lambda done:None,inform=lambda *a:None)
app.version_label.configure(text=''); app.found_installs=[("7.3.0",exe)]; app.update_selection(); app.render_setup()
root.geometry('956x688+100+60'); root.deiconify(); w.dark_title(root)
def grab(win,name,box=None):
    for _ in range(8): root.update(); root.after(40); 
    h=u.GetAncestor(win.winfo_id(),2); r=W.RECT(); u.GetWindowRect(h,C.byref(r)); a,b=r.right-r.left,r.bottom-r.top
    u.GetWindowDC.restype=W.HDC; u.GetWindowDC.argtypes=[W.HWND]; g.CreateCompatibleDC.restype=g.CreateCompatibleBitmap.restype=g.SelectObject.restype=W.HANDLE
    g.CreateCompatibleDC.argtypes=[W.HDC]; g.CreateCompatibleBitmap.argtypes=[W.HDC,C.c_int,C.c_int]; g.SelectObject.argtypes=[W.HDC,W.HANDLE]; u.PrintWindow.argtypes=[W.HWND,W.HDC,W.UINT]
    g.GetDIBits.argtypes=[W.HDC,W.HANDLE,W.UINT,W.UINT,C.c_void_p,C.c_void_p,W.UINT]
    dc=u.GetWindowDC(h); m=g.CreateCompatibleDC(dc); bm=g.CreateCompatibleBitmap(dc,a,b); g.SelectObject(m,bm); u.PrintWindow(h,m,2)
    import struct; bi=C.create_string_buffer(struct.pack('<IiiHHIIiiII',40,a,-b,1,32,0,0,0,0,0,0),60); buf=C.create_string_buffer(a*b*4); g.GetDIBits(m,bm,0,b,buf,bi,0)
    im=Image.frombuffer('RGB',(a,b),buf.raw,'raw','BGRX',0,1).crop((8,1,a-8,b-8)); im=im.crop(box(im)) if box else im; im=im.quantize(256,dither=0); im.save(out/f'{name}-{lang}.png',optimize=True); print(name,lang,im.size,(out/f'{name}-{lang}.png').stat().st_size)
u.GetAncestor.restype=W.HWND; u.GetAncestor.argtypes=[W.HWND,W.UINT]
app.take_status((True,RekordboxState(False)))
app.tabs.select(app.setup_tab); root.geometry('956x790'); grab(root,'setup')
state['c']=missing; app.run_setup_check(); app.start(); app.take_line('@@BEREIT'); app.toggle_guide(); root.geometry('956x1000'); root.update(); app.setup_tab.see(app.mapping_guide); root.update(); m=app.mapping_guide; top=m.winfo_rooty()-root.winfo_rooty()+30; grab(root,'mapping',lambda im:(20,top-8,im.width-46,top+m.winfo_height()+8))
app.toggle_guide(); state['c']=checks; app.run_setup_check(); app.take_status((True,RekordboxState(True,'7.3.0',True)))
tabs=[x for x in app.tabs.tabs()]
app.tabs.select(tabs[0]); root.geometry('956x688'); app.take_line('@@MODUS 1 0'); grab(root,'pads')
app.tabs.select(tabs[1]); root.geometry('956x650'); grab(root,'jogwheel')
def later():
    top=[x for x in root.winfo_children() if isinstance(x,tk.Toplevel) and x.winfo_viewable()][-1]; grab(top,'driver'); shutil.rmtree(tmp,True); shutil.rmtree(ip.parent,True); os._exit(0)
root.after(700,later)
w.Dialog(root,t("win.dlg.sx_driver.title"),t("win.dlg.sx_driver.text"),[(t("dlg.ok"),None,"accent")],tick=(t("dlg.never_again"),tk.BooleanVar(root,False))).run()
