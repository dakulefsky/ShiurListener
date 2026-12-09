"""Compact, resizable Win32 transport; only changed controls are repainted."""
import ctypes,sys,threading,pathlib,time
from language import DEFAULT_LANGUAGE, translate as localized
from suite_theme import ACCENT, DISABLED, INK, PANEL, RADIUS, SELECTION, WINDOWS_FONT, mini_player_theme

MIN_SIZE=(250,112)
FRAMELESS_STYLE=0x82040000 # popup, clip children, resize frame; no caption
DEFAULT_SIZE=(360,150)
COLLAPSED_SIZE=(164,56)
COLLAPSED_MIN_SIZE=(140,52)
HOVER_SIZE=(260,56)

def display(state,tracks,language='en'):
 track=next((t for t in tracks if t['id']==state['currentId']),None)
 title=track['name'] if track else localized(language,'Choose a recordings folder')
 n=state.get('skipSeconds',15)
 return title,('Pause' if state['status']=='playing' or state.get('playRequested') else 'Play'),f'−{n}',f'+{n}'

def timing(state,include_speed=True,language='en'):
 def fmt(value):
  value=max(0,int(value));return f'{value//3600}:{value%3600//60:02}:{value%60:02}' if value>=3600 else f'{value//60}:{value%60:02}'
 position=state.get('position',0);duration=state.get('duration',0)
 remaining=localized(language,'{time} left',time=fmt(max(0,duration-position)))
 text=f'{fmt(position)}  ·  {remaining}' if duration else fmt(position)
 return text+(f"  ·  {state.get('speed',1):g}×" if include_speed else '')

def color(value,fallback):
 if not isinstance(value,str) or len(value)!=7 or value[0]!='#':value=fallback
 try:r,g,b=(int(value[i:i+2],16) for i in (1,3,5))
 except ValueError:return color(fallback,fallback)
 return r|(g<<8)|(b<<16)

def layout(width,height,collapsed=False,hovered=False,hover_left=False,collapsed_width=None,seek_hovered=False):
 """Client coordinates; title, transport, timing and a clickable progress strip."""
 if collapsed:
  # Keep transport large and stable; stack expand/close in a dedicated right rail.
  base_width=collapsed_width if collapsed_width is not None else width-(96 if hovered else 0)
  shift=width-base_width
  rail_x=base_width-38
  bounds={102:(10,10,42,max(30,height-20)),108:(rail_x,7,24,18),109:(rail_x,height-25,24,18)}
  if hovered:
   if hover_left:
    bounds={ident:(x+shift,y,w,h) for ident,(x,y,w,h) in bounds.items()}
    bounds.update({101:(10,10,44,max(30,height-20)),103:(58,10,44,max(30,height-20))})
   else:bounds.update({101:(base_width+4,10,40,max(30,height-20)),103:(base_width+50,10,40,max(30,height-20))})
  return bounds
 width=max(250,width);height=max(112,height);pad=14;gap=8
 available=width-2*pad-3*gap;back=int(available*.19);play=int(available*.32);speed=available-2*back-play
 row_height=max(26,min(44,height-74));bottom=height-38
 return {100:(pad,6,width-148,22),108:(width-112,8,30,22),105:(width-76,8,30,22),109:(width-40,8,30,22),
         101:(pad,34,back,row_height),102:(pad+back+gap,34,play,row_height),
         103:(pad+back+play+2*gap,34,back,row_height),106:(width-pad-speed,34,speed,row_height),
         104:(pad,bottom,width-2*pad,20),107:(pad,height-16,width-2*pad,8)} | ({110:(pad,bottom,width-2*pad,20)} if seek_hovered else {})

def hit_test(x,y,width,height,collapsed=False,hovered=False,hover_left=False,collapsed_width=None,seek_hovered=False):
 """Prioritize resize borders so edge controls never steal resize gestures."""
 # Give the native resize frame first refusal. On the collapsed pill the expand
 # and close buttons sit close to the corners; testing controls first made the
 # resize hit targets disappear precisely where users expect to grab them.
 edge=8
 left=x<edge;right=x>=width-edge;top=y<edge;bottom=y>=height-edge
 if top and left:return 13
 if top and right:return 14
 if bottom and left:return 16
 if bottom and right:return 17
 if left:return 10
 if right:return 11
 if top:return 12
 if bottom:return 15
 for ident,(bx,by,bw,bh) in layout(width,height,collapsed,hovered,hover_left,collapsed_width,seek_hovered).items():
  if ident in (101,102,103,105,106,107,108,109,110) and bx<=x<bx+bw and by<=y<by+bh:return 1
 return 2 # Only empty surface is draggable.

class HoverIntent:
 """Delay layout changes and ignore pointer noise while clicking or dragging."""
 def __init__(self):self.open=False;self.candidate=None;self.since=0.
 def reset(self):self.open=False;self.candidate=None
 def update(self,inside,now,blocked=False):
  if blocked or inside==self.open:self.candidate=None;return self.open
  if self.candidate!=inside:self.candidate=inside;self.since=now
  delay=.2 if inside else .45
  if now-self.since>=delay:self.open=inside;self.candidate=None
  return self.open

class FloatingBar:
 def __init__(self,player):self.player=player;self.language=player.saved.get('language',DEFAULT_LANGUAGE);self.thread=None;self.hwnd=None;self.ready=threading.Event();self.status='';self.post=None
 def start(self):
  if sys.platform!='win32':self.status='Floating desktop bar is available on Windows.';return
  self.thread=threading.Thread(target=self._run_guarded,name='shiur-floating-bar',daemon=True);self.thread.start();self.ready.wait(3)
 def _run_guarded(self):
  try:self.run()
  except Exception as e:self.status=str(e);self.ready.set();print('Floating bar unavailable: '+str(e),flush=True)
 def toggle(self):
  if not self.hwnd:raise RuntimeError(self.status or 'Floating bar is not ready.')
  self.post(self.hwnd,0x8001,0,0)
 def set_visible(self,visible):
  if not self.hwnd:raise RuntimeError(self.status or 'Floating bar is not ready.')
  self.post(self.hwnd,0x8003,int(bool(visible)),0)
 def close(self):
  if self.hwnd:self.post(self.hwnd,0x8002,0,0)
  if self.thread:self.thread.join(timeout=3)
 def run(self):
  from ctypes import wintypes as w
  from native_rendering import SmoothDrawing
  from rendering import rounded_png,icon_png
  smooth=SmoothDrawing()
  user=ctypes.WinDLL('user32',use_last_error=True);gdi=ctypes.WinDLL('gdi32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
  LRESULT=ctypes.c_ssize_t;PROC=ctypes.WINFUNCTYPE(LRESULT,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
  class WNDCLASS(ctypes.Structure):
   _fields_=[('style',w.UINT),('proc',PROC),('clsExtra',ctypes.c_int),('wndExtra',ctypes.c_int),('instance',w.HINSTANCE),('icon',w.HICON),('cursor',w.HANDLE),('brush',w.HBRUSH),('menu',w.LPCWSTR),('name',w.LPCWSTR)]
  class DRAWITEM(ctypes.Structure):
   _fields_=[('type',w.UINT),('id',w.UINT),('item',w.UINT),('action',w.UINT),('state',w.UINT),('hwnd',w.HWND),('dc',w.HDC),('rect',w.RECT),('data',ctypes.c_size_t)]
  class PAINTSTRUCT(ctypes.Structure):
   _fields_=[('dc',w.HDC),('erase',w.BOOL),('rect',w.RECT),('restore',w.BOOL),('update',w.BOOL),('reserved',ctypes.c_byte*32)]
  class MONITORINFO(ctypes.Structure):
   _fields_=[('size',w.DWORD),('monitor',w.RECT),('work',w.RECT),('flags',w.DWORD)]
  class MINMAXINFO(ctypes.Structure):
   _fields_=[('reserved',w.POINT),('maxSize',w.POINT),('maxPosition',w.POINT),('minTrackSize',w.POINT),('maxTrackSize',w.POINT)]
  def bind(dll,name,result,args):
   fn=getattr(dll,name);fn.restype=result;fn.argtypes=args;return fn
  create=bind(user,'CreateWindowExW',w.HWND,[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID])
  default=bind(user,'DefWindowProcW',LRESULT,[w.HWND,w.UINT,w.WPARAM,w.LPARAM]);register=bind(user,'RegisterClassW',w.ATOM,[ctypes.POINTER(WNDCLASS)])
  self.post=bind(user,'PostMessageW',w.BOOL,[w.HWND,w.UINT,w.WPARAM,w.LPARAM]);show=bind(user,'ShowWindow',w.BOOL,[w.HWND,ctypes.c_int]);destroy=bind(user,'DestroyWindow',w.BOOL,[w.HWND]);settext=bind(user,'SetWindowTextW',w.BOOL,[w.HWND,w.LPCWSTR]);invalidate=bind(user,'InvalidateRect',w.BOOL,[w.HWND,ctypes.POINTER(w.RECT),w.BOOL])
  enable=bind(user,'EnableWindow',w.BOOL,[w.HWND,w.BOOL]);move=bind(user,'MoveWindow',w.BOOL,[w.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.BOOL])
  setstyle=bind(user,'SetWindowLongW',ctypes.c_long,[w.HWND,ctypes.c_int,ctypes.c_long])
  setpos=bind(user,'SetWindowPos',w.BOOL,[w.HWND,w.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.UINT])
  getrect=bind(user,'GetWindowRect',w.BOOL,[w.HWND,ctypes.POINTER(w.RECT)]);clientrect=bind(user,'GetClientRect',w.BOOL,[w.HWND,ctypes.POINTER(w.RECT)]);metrics=bind(user,'GetSystemMetrics',ctypes.c_int,[ctypes.c_int])
  beginpaint=bind(user,'BeginPaint',w.HDC,[w.HWND,ctypes.POINTER(PAINTSTRUCT)]);endpaint=bind(user,'EndPaint',w.BOOL,[w.HWND,ctypes.POINTER(PAINTSTRUCT)])
  keystate=bind(user,'GetAsyncKeyState',ctypes.c_short,[ctypes.c_int])
  monitorfrom=bind(user,'MonitorFromPoint',w.HANDLE,[w.POINT,w.DWORD]);monitorinfo=bind(user,'GetMonitorInfoW',w.BOOL,[w.HANDLE,ctypes.POINTER(MONITORINFO)])
  def work_area(origin):
   info=MONITORINFO();info.size=ctypes.sizeof(info)
   monitor=monitorfrom(w.POINT(origin[0]+72,origin[1]+22),2)
   if monitor and monitorinfo(monitor,ctypes.byref(info)) and info.work.right>info.work.left and info.work.bottom>info.work.top:
    return info.work.left,info.work.top,info.work.right-info.work.left,info.work.bottom-info.work.top
   return tuple(metrics(i) for i in [76,77,78,79])
  getcursor=bind(user,'GetCursorPos',w.BOOL,[ctypes.POINTER(w.POINT)]);screenclient=bind(user,'ScreenToClient',w.BOOL,[w.HWND,ctypes.POINTER(w.POINT)])
  getmessage=bind(user,'GetMessageW',ctypes.c_int,[ctypes.POINTER(w.MSG),w.HWND,w.UINT,w.UINT]);translate=bind(user,'TranslateMessage',w.BOOL,[ctypes.POINTER(w.MSG)]);dispatch=bind(user,'DispatchMessageW',LRESULT,[ctypes.POINTER(w.MSG)]);quitmessage=bind(user,'PostQuitMessage',None,[ctypes.c_int])
  timer=bind(user,'SetTimer',ctypes.c_size_t,[w.HWND,ctypes.c_size_t,w.UINT,ctypes.c_void_p]);killtimer=bind(user,'KillTimer',w.BOOL,[w.HWND,ctypes.c_size_t]);send=bind(user,'SendMessageW',LRESULT,[w.HWND,w.UINT,w.WPARAM,w.LPARAM])
  brush=bind(gdi,'CreateSolidBrush',w.HBRUSH,[w.DWORD]);delete=bind(gdi,'DeleteObject',w.BOOL,[w.HGDIOBJ]);fill=bind(user,'FillRect',ctypes.c_int,[w.HDC,ctypes.POINTER(w.RECT),w.HBRUSH]);drawtext=bind(user,'DrawTextW',ctypes.c_int,[w.HDC,w.LPCWSTR,ctypes.c_int,ctypes.POINTER(w.RECT),w.UINT]);setcolor=bind(gdi,'SetTextColor',w.DWORD,[w.HDC,w.DWORD]);setbg=bind(gdi,'SetBkMode',ctypes.c_int,[w.HDC,ctypes.c_int]);select=bind(gdi,'SelectObject',w.HGDIOBJ,[w.HDC,w.HGDIOBJ])
  fontfn=bind(gdi,'CreateFontW',w.HFONT,[ctypes.c_int]*5+[w.DWORD]*8+[w.LPCWSTR]);getmodule=bind(kernel,'GetModuleHandleW',w.HMODULE,[w.LPCWSTR]);cursor=bind(user,'LoadCursorW',w.HANDLE,[w.HINSTANCE,ctypes.c_void_p])
  roundrect=bind(gdi,'RoundRect',w.BOOL,[w.HDC]+[ctypes.c_int]*6);penfn=bind(gdi,'CreatePen',w.HPEN,[ctypes.c_int,ctypes.c_int,w.DWORD])
  polygon=bind(gdi,'Polygon',w.BOOL,[w.HDC,ctypes.POINTER(w.POINT),ctypes.c_int])
  linefrom=bind(gdi,'MoveToEx',w.BOOL,[w.HDC,ctypes.c_int,ctypes.c_int,ctypes.c_void_p]);lineto=bind(gdi,'LineTo',w.BOOL,[w.HDC,ctypes.c_int,ctypes.c_int])
  region=bind(gdi,'CreateRoundRectRgn',w.HANDLE,[ctypes.c_int]*6);setregion=bind(user,'SetWindowRgn',ctypes.c_int,[w.HWND,w.HANDLE,w.BOOL])
  try:
   dwm=ctypes.WinDLL('dwmapi',use_last_error=True)
   corner=bind(dwm,'DwmSetWindowAttribute',ctypes.c_long,[w.HWND,w.DWORD,ctypes.c_void_p,w.DWORD])
  except OSError:corner=None
  addfont=bind(gdi,'AddFontResourceExW',ctypes.c_int,[w.LPCWSTR,w.DWORD,w.LPVOID]);removefont=bind(gdi,'RemoveFontResourceExW',w.BOOL,[w.LPCWSTR,w.DWORD,w.LPVOID])
  fontpath=pathlib.Path(__file__).resolve().parent/'assets/Rubik.ttf';fontloaded=bool(fontpath.exists() and addfont(str(fontpath),0x10,None))
  current_family=WINDOWS_FONT
  controls={};labels={101:'−15',102:'Play',103:'+15',105:'Open',106:'1x',108:'−',109:'Close mini player'};palette={};resources=[];font=None
  progress_ratio=0.;last_progress=None;hot_control=None
  texts={};enabled={};visible=self.player.saved.get('floatingVisible',False)
  collapsed=bool(self.player.saved.get('floatingCollapsed',False));expanded_size=list(DEFAULT_SIZE);hovered=False;seek_hovered=False;hover_intent=HoverIntent();sizing=False;hover_origin=None;last_layout=None;hover_left=False
  collapsed_size=self.player.saved.get('floatingCollapsedSize',list(COLLAPSED_SIZE))
  if not isinstance(collapsed_size,list) or len(collapsed_size)!=2 or not all(isinstance(v,int) for v in collapsed_size):collapsed_size=list(COLLAPSED_SIZE)
  collapsed_size=[max(COLLAPSED_MIN_SIZE[i],min(collapsed_size[i],2000)) for i in range(2)]
  def collapsed_hover_size():return (max(HOVER_SIZE[0],collapsed_size[0]+96),max(HOVER_SIZE[1],collapsed_size[1]))
  def apply_mode(mode_change=False):
   nonlocal hover_origin,hover_left
   if mode_change:
    # Replacing GWL_STYLE must retain WS_VISIBLE or Windows hides every child.
    style=FRAMELESS_STYLE|(0x10000000 if visible else 0)
    setstyle(self.hwnd,-16,ctypes.c_int32(style).value)
   hover_size=collapsed_hover_size()
   size=(hover_size if hovered else collapsed_size) if collapsed else expanded_size
   rect=w.RECT();getrect(self.hwnd,ctypes.byref(rect))
   # Keep the restored window on screen, even after dragging the pill to an edge.
   origin=hover_origin or (rect.left,rect.top)
   left,top,width,height=work_area(origin)
   hover_left=bool(collapsed and hovered and origin[0]+hover_size[0]>left+width)
   size=(min(size[0],max(1,width)),min(size[1],max(1,height)))
   desired_x=origin[0]-(hover_size[0]-collapsed_size[0] if hover_left else 0)
   x=max(left,min(desired_x,left+max(0,width-size[0])));y=max(top,min(origin[1],top+max(0,height-size[1])))
   setpos(self.hwnd,None,x,y,*size,0x0034 if mode_change else 0x0014)
   if not hovered:hover_origin=None
   resize();invalidate(self.hwnd,None,False)
  def resize():
   nonlocal last_progress,last_layout
   if not self.hwnd:return
   rect=w.RECT();clientrect(self.hwnd,ctypes.byref(rect))
   signature=(rect.right,rect.bottom,collapsed,hovered,hover_left,seek_hovered)
   if signature==last_layout:return
   last_layout=signature
   bounds=layout(rect.right,rect.bottom,collapsed,hovered,hover_left,collapsed_size[0],seek_hovered)
   for ident,handle in controls.items():show(handle,0 if ident==104 and seek_hovered else 5 if ident in bounds else 0)
   for ident,(x,y,width,height) in bounds.items():
    if ident in controls:move(controls[ident],x,y,width,height,True)
   # Windows 11 supplies antialiased corners; older Windows gets a rounded region.
   preference=ctypes.c_int(2)
   rounded=corner and corner(self.hwnd,33,ctypes.byref(preference),4)==0
   if not rounded:
    clip=region(0,0,rect.right+1,rect.bottom+1,28 if collapsed else 24,28 if collapsed else 24)
    if clip and not setregion(self.hwnd,clip,True):delete(clip)
   last_progress=None
  def update():
   nonlocal palette,font,current_family,progress_ratio,last_progress,hot_control,seek_hovered
   with self.player.lock:state=self.player.snapshot();tracks=self.player.tracks;desired_palette=mini_player_theme(self.player.saved.get('floatingTheme',{}))
   next_hot=None
   if visible:
    point=w.POINT()
    if getcursor(ctypes.byref(point)):
     local=w.POINT(point.x,point.y)
     if screenclient(self.hwnd,ctypes.byref(local)):
      rect=w.RECT();clientrect(self.hwnd,ctypes.byref(rect))
      current_layout=layout(rect.right,rect.bottom,collapsed,hovered,hover_left,collapsed_size[0],seek_hovered)
      time_bounds=current_layout.get(104)
      next_seek=bool(not collapsed and time_bounds and time_bounds[0]<=local.x<time_bounds[0]+time_bounds[2] and time_bounds[1]<=local.y<time_bounds[1]+time_bounds[3])
      if next_seek!=seek_hovered:
       seek_hovered=next_seek;resize()
       current_layout=layout(rect.right,rect.bottom,collapsed,hovered,hover_left,collapsed_size[0],seek_hovered)
      for ident,(x,y,width,height) in current_layout.items():
       if ident in labels and x<=local.x<x+width and y<=local.y<y+height:next_hot=ident;break
      scrub=current_layout.get(110)
      if not collapsed and scrub and scrub[0]<=local.x<scrub[0]+scrub[2] and scrub[1]<=local.y<scrub[1]+scrub[3] and (keystate(1)&0x8000):
       with self.player.lock:
        seek_state=self.player.snapshot()
        if seek_state.get('currentId') and seek_state.get('duration',0)>0:
         self.player.command({'op':'seek','value':max(0,min(1,(local.x-scrub[0])/max(1,scrub[2])))*seek_state['duration']})
   if next_hot!=hot_control:
    for ident in (hot_control,next_hot):
     if ident in controls:invalidate(controls[ident],None,False)
    hot_control=next_hot
   desired=desired_palette['fontFamily']
   if desired!=current_family:
    replacement=fontfn(-16,0,0,0,500,0,0,0,1,0,0,5,0,desired)
    if replacement:
     old=font;font=replacement;current_family=desired
     for handle in controls.values():send(handle,0x0030,font,1)
     if old:delete(old)
   if not resources or desired_palette!=palette:
    palette=desired_palette;background=brush(color(palette.get('surface'),PANEL))
    if resources:delete(resources.pop())
    resources.append(background)
    if self.hwnd:invalidate(self.hwnd,None,False)
    for handle in controls.values():invalidate(handle,None,False)
   for ident in (101,102,103,107):
    available=bool(tracks) if ident==102 else bool(state.get('currentId'))
    if ident==107:available=available and state.get('duration',0)>0
    if enabled.get(ident)!=available:enable(controls[ident],available);enabled[ident]=available
   duration=state.get('duration',0);progress_ratio=max(0,min(1,state.get('position',0)/duration)) if duration else 0.
   rect=w.RECT();clientrect(controls[107],ctypes.byref(rect))
   progress=(rect.right,rect.bottom,round(max(0,rect.right)*progress_ratio),enabled[107])
   if last_progress!=progress:invalidate(controls[107],None,False);last_progress=progress
   title,play,back,forward=display(state,tracks,self.language)
   values={100:title,102:play,101:back,103:forward,104:timing(state,False,self.language),105:'Open',106:f"{state.get('speed',1):g}x",108:'↗' if collapsed else '−'}
   for ident,text in values.items():
    if texts.get(ident)!=text:
     texts[ident]=text
     if ident in labels:labels[ident]=text
     settext(controls[ident],localized(self.language,text) if ident in labels else text)
  def proc(hwnd,msg,wp,lp):
   nonlocal visible,collapsed,expanded_size,hovered,sizing,hover_origin
   try:
    if msg==0x0024:
     info=ctypes.cast(lp,ctypes.POINTER(MINMAXINFO)).contents
     info.minTrackSize.x=(collapsed_hover_size()[0] if hovered else COLLAPSED_MIN_SIZE[0]) if collapsed else MIN_SIZE[0]
     info.minTrackSize.y=COLLAPSED_MIN_SIZE[1] if collapsed else MIN_SIZE[1];return 0
    if msg==0x0083:return 0 # Remove the native non-client frame, retaining resize semantics.
    if msg==0x0084:
     rect=w.RECT();getrect(hwnd,ctypes.byref(rect))
     x=ctypes.c_short(lp&0xffff).value-rect.left;y=ctypes.c_short((lp>>16)&0xffff).value-rect.top
     client=w.RECT();clientrect(hwnd,ctypes.byref(client))
     return hit_test(x,y,client.right,client.bottom,collapsed,hovered,hover_left,collapsed_size[0],seek_hovered)
    if msg==0x0005:resize();return 0
    if msg==0x0231:sizing=True;return 0
    if msg==0x0232:
     sizing=False;hover_origin=None;hover_intent.candidate=None
     rect=w.RECT()
     if getrect(hwnd,ctypes.byref(rect)):
      with self.player.lock:
       if collapsed and hovered:hover_origin=(rect.left+(collapsed_hover_size()[0]-collapsed_size[0] if hover_left else 0),rect.top)
       self.player.saved['floatingPosition']=list(hover_origin or (rect.left,rect.top))
       if collapsed:
        measured_width=rect.right-rect.left
        if hovered:measured_width-=collapsed_hover_size()[0]-collapsed_size[0]
        collapsed_size[:]=[max(COLLAPSED_MIN_SIZE[0],measured_width),max(COLLAPSED_MIN_SIZE[1],rect.bottom-rect.top)]
        self.player.saved['floatingCollapsedSize']=list(collapsed_size)
       else:
        expanded_size=[max(MIN_SIZE[0],rect.right-rect.left),max(MIN_SIZE[1],rect.bottom-rect.top)];self.player.saved['floatingSize']=expanded_size
       self.player.persist()
     if collapsed and hovered:apply_mode()
     return 0
    if msg in (0x0010,0x8001,0x8003):
     visible=bool(wp) if msg==0x8003 else False if msg==0x0010 else not visible;show(hwnd,4 if visible else 0)
     if not visible:
      hover_intent.reset()
      if hovered:hovered=False;apply_mode()
     with self.player.lock:self.player.saved['floatingVisible']=visible;self.player.persist()
     return 0
    if msg==0x8002:destroy(hwnd);return 0
    if msg==0x0002:killtimer(hwnd,1);quitmessage(0);return 0
    if msg==0x0021:return 3
    if msg==0x0113:
     if collapsed and visible:
      point=w.POINT();rect=w.RECT()
      if getcursor(ctypes.byref(point)) and getrect(hwnd,ctypes.byref(rect)):
       inside=rect.left<=point.x<rect.right and rect.top<=point.y<rect.bottom
       # Do not grow the pill while the pointer is near its current resize
       # border. Otherwise the hover expansion moves the edge away from the
       # pointer, turning a simple resize into a chase-the-corner game.
       edge=10
       near_resize_edge=inside and (point.x<rect.left+edge or point.x>=rect.right-edge or point.y<rect.top+edge or point.y>=rect.bottom-edge)
       desired=hover_intent.update(inside,time.monotonic(),blocked=sizing or near_resize_edge or bool(keystate(1)&0x8000))
       if desired!=hovered:
        if desired:hover_origin=(rect.left,rect.top)
        hovered=desired;apply_mode()
     update();return 0
    if msg==0x0111:
     ident=wp&0xffff
     if (wp>>16)==0 and ident==109:
      return proc(hwnd,0x0010,0,0)
     if (wp>>16)==0 and ident==108:
      collapsed=not collapsed;hovered=False;hover_origin=None;hover_intent.reset()
      with self.player.lock:self.player.saved['floatingCollapsed']=collapsed;self.player.persist()
      apply_mode(mode_change=True);update();return 0
     if (wp>>16)==0 and ident in (107,110):
      # Both the normal progress strip and the hover-to-scrub replacement
      # must respond to a click. Previously ID 110 only worked while dragging
      # because the timer polled the mouse button; a simple click was ignored.
      target=controls[ident];point=w.POINT();rect=w.RECT()
      if getcursor(ctypes.byref(point)) and screenclient(target,ctypes.byref(point)) and clientrect(target,ctypes.byref(rect)) and rect.right>0:
       with self.player.lock:
        state=self.player.snapshot()
        if state.get('currentId') and state.get('duration',0)>0:self.player.command({'op':'seek','value':max(0,min(1,point.x/rect.right))*state['duration']})
       update()
      return 0
     if (wp>>16)==0 and ident==105:
      callback=getattr(self.player,'show_window',None)
      if callback:callback()
      return 0
     if (wp>>16)==0 and ident in (101,102,103,106):
      action={'op':'speed_cycle'} if ident==106 else {'op':'toggle'} if ident==102 else {'op':'skip','direction':-1 if ident==101 else 1}
      self.player.command(action);update();return 0
    if msg==0x000F:
     paint=PAINTSTRUCT();dc=beginpaint(hwnd,ctypes.byref(paint))
     try:
      if dc and resources:fill(dc,ctypes.byref(paint.rect),resources[0])
     finally:endpaint(hwnd,ctypes.byref(paint))
     return 0
    if msg==0x0014:
     rect=w.RECT();clientrect(hwnd,ctypes.byref(rect))
     if resources:fill(wp,ctypes.byref(rect),resources[0])
     return 1
    if msg==0x0138:
     setbg(wp,1);setcolor(wp,color(palette.get('onSurface'),INK));return resources[0] if resources else 0
    if msg==0x002B:
     item=ctypes.cast(lp,ctypes.POINTER(DRAWITEM)).contents;primary=item.id==102
     if item.id in (107,110):
      if resources:fill(item.dc,ctypes.byref(item.rect),resources[0])
      middle=(item.rect.top+item.rect.bottom)//2
      thickness=4 if item.id==110 else 2
      track=w.RECT(item.rect.left+2,middle-thickness//2,item.rect.right-2,middle+(thickness+1)//2)
      background=brush(color(palette.get('surfaceContainer'),SELECTION));fill(item.dc,ctypes.byref(track),background);delete(background)
      track_width=max(0,track.right-track.left)
      if progress_ratio>0:
       track.right=track.left+round(track_width*progress_ratio)
       foreground=brush(color(palette.get('primary'),ACCENT));fill(item.dc,ctypes.byref(track),foreground);delete(foreground)
      if item.id==110:
       center=item.rect.left+2+round(track_width*progress_ratio)
       thumb_color=color(palette.get('primary'),ACCENT);thumb=brush(thumb_color);pen=penfn(0,1,thumb_color);oldb=select(item.dc,thumb);oldp=select(item.dc,pen)
       roundrect(item.dc,center-4,middle-7,center+4,middle+7,8,8)
       select(item.dc,oldp);select(item.dc,oldb);delete(pen);delete(thumb)
      return 1
     active=item.id==hot_control or bool(item.state&1)
     shade=color(palette.get('primary') if primary else palette.get('surfaceContainer' if active else 'surface'),ACCENT if primary else SELECTION if active else PANEL)
     if resources:fill(item.dc,ctypes.byref(item.rect),resources[0])
     fill_hex=f'#{shade&255:02x}{(shade>>8)&255:02x}{(shade>>16)&255:02x}'
     width=item.rect.right-item.rect.left;height=item.rect.bottom-item.rect.top
     painted=smooth.draw(item.dc,item.rect.left+1,item.rect.top+1,max(1,width-2),max(1,height-2),rounded_png(max(1,width-2),max(1,height-2),RADIUS,fill_hex))
     if not painted:
      b=brush(shade);pen=penfn(0,1,shade);oldbrush=select(item.dc,b);oldpen=select(item.dc,pen)
      roundrect(item.dc,item.rect.left+1,item.rect.top+1,item.rect.right-1,item.rect.bottom-1,2*RADIUS,2*RADIUS)
      select(item.dc,oldpen);select(item.dc,oldbrush);delete(pen);delete(b)
     ink=color(palette.get('onPrimary') if primary else palette.get('onSurface'),PANEL if primary else INK)
     if item.state&4:ink=color(DISABLED,DISABLED)
     setcolor(item.dc,ink);setbg(item.dc,1)
     if item.id in (102,105,108,109):
      cx=(item.rect.left+item.rect.right)//2;cy=(item.rect.top+item.rect.bottom)//2
      name=('Pause' if labels[102]=='Pause' else 'Play') if item.id==102 else 'Close' if item.id==109 else 'Collapse' if item.id==108 and not collapsed else 'Expand'
      ink_hex=f'#{ink&255:02x}{(ink>>8)&255:02x}{(ink>>16)&255:02x}'
      if smooth.draw(item.dc,cx-11,cy-11,22,22,icon_png(name,ink_hex)):return 1
      iconbrush=brush(ink);iconpen=penfn(0,2,ink);oldb=select(item.dc,iconbrush);oldp=select(item.dc,iconpen)
      if item.id==102:
       if labels[102]=='Pause':
        for offset in (-5,3):
         r=w.RECT(cx+offset,cy-6,cx+offset+3,cy+6);fill(item.dc,ctypes.byref(r),iconbrush)
       else:
        points=(w.POINT*3)(w.POINT(cx-4,cy-7),w.POINT(cx+6,cy),w.POINT(cx-4,cy+7));polygon(item.dc,points,3)
      elif item.id==109:
       linefrom(item.dc,cx-5,cy-5,None);lineto(item.dc,cx+5,cy+5)
       linefrom(item.dc,cx-5,cy+5,None);lineto(item.dc,cx+5,cy-5)
      elif item.id==108 and not collapsed:linefrom(item.dc,cx-5,cy,None);lineto(item.dc,cx+5,cy)
      else:
       linefrom(item.dc,cx-5,cy+5,None);lineto(item.dc,cx+5,cy-5)
       linefrom(item.dc,cx-3,cy-5,None);lineto(item.dc,cx+5,cy-5);lineto(item.dc,cx+5,cy+3)
      select(item.dc,oldp);select(item.dc,oldb);delete(iconpen);delete(iconbrush)
      return 1
     old=select(item.dc,font);drawtext(item.dc,localized(self.language,labels.get(item.id,'')),-1,ctypes.byref(item.rect),0x25);select(item.dc,old);return 1
   except Exception as e:
    with self.player.lock:self.player.error=str(e)
    return 0
   return default(hwnd,msg,wp,lp)
  self.callback=PROC(proc)
  try:
   instance=getmodule(None);name='ShiurPlayerFloatingTransport'
   cls=WNDCLASS(0,self.callback,0,0,instance,None,cursor(None,ctypes.c_void_p(32512)),None,None,name)
   if not register(ctypes.byref(cls)):raise OSError(ctypes.get_last_error(),'Could not register floating bar window.')
   font=fontfn(-16,0,0,0,500,0,0,0,1,0,0,5,0,current_family)
   position=self.player.saved.get('floatingPosition',[80,80]);x,y=position if isinstance(position,list) and len(position)==2 and all(isinstance(v,int) for v in position) else [80,80]
   size=self.player.saved.get('floatingSize',list(DEFAULT_SIZE))
   if not isinstance(size,list) or len(size)!=2 or not all(isinstance(v,int) for v in size):size=list(DEFAULT_SIZE)
   bar_width=max(MIN_SIZE[0],size[0]);bar_height=max(MIN_SIZE[1],size[1])
   expanded_size=[bar_width,bar_height]
   if collapsed:bar_width,bar_height=collapsed_size
   left,top,width,height=work_area((x,y))
   if width>0 and height>0:
    bar_width=min(bar_width,max(1,width));bar_height=min(bar_height,max(1,height))
    x=max(left,min(x,left+max(0,width-bar_width)));y=max(top,min(y,top+max(0,height-bar_height)))
   # Frameless popup: custom hit targets retain resizing without a Windows title bar.
   # Keep WS_THICKFRAME in both modes; custom hit testing supplies the resize edges.
   self.hwnd=create(0x08000088,name,'Shiur Player Mini',FRAMELESS_STYLE,x,y,bar_width,bar_height,None,None,instance,None)
   if not self.hwnd:raise OSError(ctypes.get_last_error(),'Could not create floating bar.')
   for ident in (100,104):controls[ident]=create(0,'STATIC','',0x50004000,0,0,1,1,self.hwnd,ident,instance,None)
   # SS_OWNERDRAW | SS_NOTIFY: clickable, without claiming a keyboard tab stop.
   controls[107]=create(0,'STATIC',localized(self.language,'Seek position'),0x5000010D,0,0,1,1,self.hwnd,107,instance,None)
   controls[110]=create(0,'STATIC',localized(self.language,'Scrub position'),0x5000010D,0,0,1,1,self.hwnd,110,instance,None)
   for ident,text in labels.items():controls[ident]=create(0,'BUTTON',localized(self.language,text),0x5001000B,0,0,1,1,self.hwnd,ident,instance,None)
   if not all(controls.values()):raise RuntimeError('Could not create floating controls.')
   for handle in controls.values():send(handle,0x0030,font,1)
   resize();update();timer(self.hwnd,1,100,None);show(self.hwnd,4 if visible else 0);self.status='ready';self.ready.set()
   message=w.MSG()
   while getmessage(ctypes.byref(message),None,0,0)>0:translate(ctypes.byref(message));dispatch(ctypes.byref(message))
  except Exception as e:self.status=str(e);print('Floating bar unavailable: '+str(e),flush=True)
  finally:
   self.ready.set();smooth.close()
   if self.hwnd:destroy(self.hwnd)
   self.hwnd=None
   if font:delete(font)
   for resource in resources:delete(resource)
   if fontloaded:removefont(str(fontpath),0x10,None)

