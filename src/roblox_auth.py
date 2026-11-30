"""Roblox public-client OAuth with PKCE and current-user encrypted persistence."""
import bpy,json,time,secrets,hashlib,base64,threading,queue,urllib.request,urllib.parse,urllib.error,webbrowser
from pathlib import Path
from http.server import HTTPServer,BaseHTTPRequestHandler
from . import credential_store
from bpy.props import StringProperty,EnumProperty
DEFAULT_CLIENT=''
REDIRECT='http://localhost:49173/roblox/callback'
SCOPES='openid profile legacy-asset:manage'
_folder=None;_client='';_tokens={};_lock=threading.RLock();_jobs=queue.Queue();_server=None;_generation=0;_status='Not connected';_busy=False

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('Unexpected OAuth redirect')

def api(path,fields=None,bearer=None):
    headers={'Accept':'application/json'};data=None
    if fields is not None:data=urllib.parse.urlencode(fields).encode();headers['Content-Type']='application/x-www-form-urlencoded'
    if bearer:headers['Authorization']='Bearer '+bearer
    req=urllib.request.Request('https://apis.roblox.com/oauth/v1/'+path,data=data,headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=25) as response:
            body=response.read(65537)
            if len(body)>65536:raise ValueError('OAuth response is too large')
            return json.loads(body)
    except urllib.error.HTTPError as exc:raise ValueError('Roblox account request failed (HTTP '+str(exc.code)+'). Reconnect or check the app permissions.') from None
    except (urllib.error.URLError,TimeoutError,ConnectionError):raise ValueError('Could not connect to Roblox for account authorization. Check your internet connection or proxy, then retry. Your saved connection has been kept.') from None

def token_record(result,client,identity=None):
    if not result.get('access_token') or not result.get('refresh_token'):raise ValueError('Roblox did not return a renewable connection')
    if result.get('token_type','').lower()!='bearer':raise ValueError('Unsupported account token type')
    if 'legacy-asset:manage' not in result.get('scope',_tokens.get('scope','')).split():raise ValueError('The app was not authorized for legacy-asset:manage asset delivery')
    return {'scope':result.get('scope',_tokens.get('scope','')),'client_id':client,'access_token':result['access_token'],'refresh_token':result['refresh_token'],'expires_at':time.time()+max(1,int(result.get('expires_in',0))),'account':identity or _tokens.get('account','Connected account')}

def persist(record):
    try:credential_store.save(_folder/'connection.dpapi',record);return True
    except RuntimeError:return False

def delivery_credential():
    global _tokens
    with _lock:
        if not _tokens:return ''
        if _tokens.get('client_id')!=_client:return ''
        generation=_generation
        if _tokens.get('expires_at',0)<time.time()+60:
            result=api('token',{'grant_type':'refresh_token','client_id':_client,'refresh_token':_tokens['refresh_token']})
            if generation!=_generation:raise ValueError('Account connection was closed')
            _tokens=token_record(result,_client);persist(_tokens)
        return ('oauth',_tokens['access_token'])

def begin(client):
    global _server,_busy,_status
    if _busy:raise ValueError('A connection request is already running')
    if not client.isdigit():raise ValueError('Enter the registered Roblox OAuth Client ID')
    verifier=secrets.token_urlsafe(64);state=secrets.token_urlsafe(32)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
    result=queue.Queue();generation=_generation
    class Callback(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            parts=urllib.parse.urlsplit(self.path);query=urllib.parse.parse_qs(parts.query)
            host=self.headers.get('Host','')
            if parts.path!='/roblox/callback' or host not in ('localhost:49173','127.0.0.1:49173') or len(query.get('state',[]))!=1 or not secrets.compare_digest(query.get('state',[''])[0],state):
                self.send_error(400);return
            if query.get('error'):result.put((None,'Roblox authorization was cancelled or denied'))
            elif len(query.get('code',[]))==1:result.put((query['code'][0],''))
            else:self.send_error(400);return
            body=b'Roblox authorization received. Return to Blender.';self.send_response(200);self.send_header('Content-Type','text/plain');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    try:server=HTTPServer(('127.0.0.1',49173),Callback)
    except OSError:raise ValueError('The local callback port 49173 is busy. Close the previous connection attempt and retry.') from None
    _server=server;server.timeout=.5;_busy=True;_status='Finish connecting in your browser'
    params={'client_id':client,'redirect_uri':REDIRECT,'scope':SCOPES,'response_type':'code','state':state,'code_challenge':challenge,'code_challenge_method':'S256'}
    url='https://apis.roblox.com/oauth/v1/authorize?'+urllib.parse.urlencode(params)
    def worker():
        global _server
        try:
            deadline=time.monotonic()+180
            while result.empty() and time.monotonic()<deadline and generation==_generation:server.handle_request()
            if generation!=_generation:return
            if result.empty():raise ValueError('Account connection timed out. Try Connect again.')
            code,error=result.get()
            if error:raise ValueError(error)
            token=api('token',{'grant_type':'authorization_code','client_id':client,'redirect_uri':REDIRECT,'code':code,'code_verifier':verifier})
            identity=api('userinfo',bearer=token.get('access_token',''))
            if not identity.get('sub'):raise ValueError('Roblox did not return an account identity')
            record=token_record(token,client,identity.get('preferred_username') or identity.get('name') or identity['sub'])
            _jobs.put((generation,record,''))
        except Exception as exc:_jobs.put((generation,None,str(exc) if isinstance(exc,ValueError) else 'Could not connect to Roblox. Check the connection and try again.'))
        finally:server.server_close();_server=None
    threading.Thread(target=worker,daemon=True).start();webbrowser.open(url)

def tick():
    global _tokens,_status,_busy
    while not _jobs.empty():
        generation,record,error=_jobs.get()
        if generation!=_generation:continue
        _busy=False
        if error:_status=error
        else:
            with _lock:_tokens=record;saved=persist(record)
            _status='Connected as '+str(record['account'])+('' if saved else ' (this session only)')
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type=='VIEW_3D':area.tag_redraw()
    return .3

def get_client(self):return _client

def set_client(self,value):
    global _client,_tokens,_status
    value=value.strip()
    if value and not value.isdigit():return
    if value!=_client:
        _client=value;_tokens={};_status='Not connected'
        if _folder:(_folder/'oauth_app.json').write_text(json.dumps({'client_id':value}))

class RBXSUITE_OT_account(bpy.types.Operator):
    bl_idname='rbx_suite.account';bl_label='Roblox Account'
    bl_description='Connect using Roblox OAuth; Roblox requires the broad legacy-asset:manage scope for authorized accessory downloads. This add-on uses it only for preview downloads'
    action:EnumProperty(items=[('CONNECT','Connect',''),('DISCONNECT','Disconnect','')])
    def execute(self,context):
        global _tokens,_status,_generation,_busy
        try:
            if self.action=='CONNECT':
                if not bpy.app.online_access:raise ValueError('Enable Blender Online Access to connect')
                begin(_client)
            else:
                _generation+=1;_busy=False
                with _lock:
                    record=_tokens;_tokens={}
                    if _folder:(_folder/'connection.dpapi').unlink(missing_ok=True)
                _status='Not connected'
                if record:
                    def revoke():
                        try:api('token/revoke',{'client_id':record['client_id'],'token':record['refresh_token']})
                        except Exception:pass
                    if bpy.app.online_access:threading.Thread(target=revoke,daemon=True).start()
            return {'FINISHED'}
        except ValueError as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}

def draw(layout,context):
    if _tokens and not _busy:
        row=layout.row(align=True)
        row.label(text='Roblox: '+str(_tokens.get('account') or 'Connected'),icon='CHECKMARK')
        row.operator('rbx_suite.account',text='',icon='UNLINKED').action='DISCONNECT'
        return
    layout.label(text='Roblox Access')
    layout.label(text=_status,icon='USER')
    row=layout.row();row.enabled=not _busy
    row.prop(context.scene,'rbx_oauth_client_id',text='App Client ID')
    layout.label(text='Roblox requires legacy asset access',icon='INFO')
    layout.label(text='Used here for preview downloads')
    if _busy:
        layout.operator('rbx_suite.account',text='Cancel Connection',icon='X').action='DISCONNECT'
    else:
        layout.operator('rbx_suite.account',text='Connect Roblox Account',icon='URL').action='CONNECT'


def register():
    global _folder,_client,_tokens,_status
    _folder=Path(bpy.utils.user_resource('DATAFILES',path='roblox_avatar_suite/account',create=True))
    try:_client=json.loads((_folder/'oauth_app.json').read_text()).get('client_id','')
    except (OSError,ValueError):_client=DEFAULT_CLIENT
    try:_tokens=credential_store.load(_folder/'connection.dpapi')
    except (RuntimeError,ValueError):_tokens={}
    if _tokens.get('client_id')!=_client:_tokens={}
    _status='Connected as '+str(_tokens.get('account','')) if _tokens else 'Not connected'
    bpy.utils.register_class(RBXSUITE_OT_account)
    bpy.types.Scene.rbx_oauth_client_id=StringProperty(get=get_client,set=set_client,description='Public OAuth Client ID; never enter a Client Secret here')
    bpy.app.timers.register(tick,first_interval=.3,persistent=True)

def unregister():
    global _generation,_tokens,_busy
    _generation+=1;_tokens={};_busy=False
    if bpy.app.timers.is_registered(tick):bpy.app.timers.unregister(tick)
    if hasattr(bpy.types.Scene,'rbx_oauth_client_id'):del bpy.types.Scene.rbx_oauth_client_id
    bpy.utils.unregister_class(RBXSUITE_OT_account)
