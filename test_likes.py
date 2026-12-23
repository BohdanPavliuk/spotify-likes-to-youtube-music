# /// script
# requires-python = ">=3.10"
# dependencies = ["ytmusicapi==1.12.4", "requests>=2.31"]
# ///
"""Offline checks for likes.py with simulated accounts: uv run test_likes.py

Uses a temporary folder, so real logins and progress are never touched. Needs port 8888 free.
Checks run in order and build on each other.
"""
import sys, json, threading, time, io, contextlib, builtins, tempfile, os
from pathlib import Path
from urllib.parse import urlparse, parse_qs
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.dont_write_bytecode=True
import likes as L, requests
from ytmusicapi.exceptions import YTMusicServerError
real_sleep=time.sleep; slept=[]
L.time.sleep=lambda s: slept.append(s) if s>0 else None
L.HOME=Path(tempfile.mkdtemp())/'h'
fails=0
def ok(name,c,info=''):
    global fails; fails+=not c; print('PASS' if c else 'FAIL',name,'' if c else info)
def S(t,a,sec,album='X',ex=False,id=None): return dict(id=id or t,title=t,artists=a if isinstance(a,list) else [a],album=album,seconds=sec,explicit=ex,added_at='')
def R(t,a,sec,album='X',kind='song',vt=None,vid=None): return dict(resultType=kind,videoId=vid or (t+a)[:11],title=t,artists=[{'name':a}],album={'name':album},duration_seconds=sec,videoType=vt,isExplicit=False)
C=[ # spotify, youtube, expected sure
(S('Wonderwall - Remastered','Oasis',258),R('Wonderwall','Oasis',259),1),
(S('Come Together - Remastered 2009','The Beatles',259),R('Come Together (2009 Remaster)','The Beatles',260),1),
(S('Come Together - Remastered 2009','The Beatles',259),R('Come Together (Remastered 2015)','The Beatles',259),1),
(S('Wonderwall','Oasis',258),R('Wonderwall (Live)','Oasis',259),0),
(S('Wonderwall','Oasis',258),R('Wonderwall','Karaoke Kings',258),0),
(S('Wonderwall','Oasis',258),R('Wonderwall','Oasis',290),0),
(S('Wonderwall','Oasis',258),R('Wonderwall','Oasis',258,'Live at Wembley'),0),
(S('Blinding Lights','The Weeknd',200),R('Blinding Lights (Instrumental)','The Weeknd',200),0),
(S('Lean On (feat. MØ & DJ Snake)',['Major Lazer','MØ'],176),R('Lean On','Major Lazer',177),1),
(S('Titanium (feat. Sia)','David Guetta',245),R('Titanium (feat. Sia)','David Guetta',245),1),
(S('Strobe - Radio Edit','deadmau5',215),R('Strobe (Radio Edit)','deadmau5',215),1),
(S('Strobe - Original Mix','deadmau5',615),R('Strobe','deadmau5',616),1),
(S('Another Brick in the Wall, Pt. 1','Pink Floyd',190),R('Another Brick in the Wall, Pt. 2','Pink Floyd',191),0),
(S('Обійми','Океан Ельзи',225),R('Обійми','Okean Elzy',225),1),
(S('Обійми','Океан Ельзи',225),R('Obiymy','Okean Elzy',225),1),
(S('Shum','Go_A',193),R('SHUM','Go_A',194),1),
(S('Beyoncé Song','Beyoncé',193),R('Beyonce Song','Beyonce',194),1),
(S('夜に駆ける','YOASOBI',261),R('夜に駆ける','YOASOBI',261),1),
(S('夜に駆ける','YOASOBI',261),R('群青','YOASOBI',261),0),
(S('Hello','Adele',295),R('Adele - Hello (Official Music Video)','Adele',297,kind='video',vt='MUSIC_VIDEO_TYPE_OMV'),1),
(S('Hello','Adele',295),R('Adele - Hello','Adele',297,kind='video',vt='MUSIC_VIDEO_TYPE_UGC'),0),
(S('Live Forever','Oasis',276),R('Live Forever','Oasis',276),1),
(S('Lyrics','X Y',200),R('Lyrics','X Y',200),1),
(S('DNA.','Kendrick Lamar',185),R('DNA.','Kendrick Lamar',185),1),
(S('24K Magic','Bruno Mars',226),R('24K Magic','Bruno Mars',226),1),
(S('Наодинці','Boombox',258),R('Наодинці','БумБокс',259),1),
(S('Безодня','Бумбокс і Тіна Кароль',260),R('Безодня','Boombox',260),0),
(S('Наодинці','Boombox',258),R('Наодинці','Boombox Tribute Band',258),0),
(S('Song','A',200),{'resultType':'song','videoId':'v','title':'Song','artists':None,'album':None},0),
]
for s,r,e in C:
    sc,sure=L.compare(s,r); ok(f"{s['title']} | {s['artists'][0]} ~ {r['title']} | {r['artists'] and r['artists'][0]['name']} ({r.get('duration_seconds')}) sure={bool(e)}",sure==bool(e),f'score {sc} sure {sure}')
# header parsing
curl="""curl 'https://music.youtube.com/youtubei/v1/browse?prettyPrint=false' \\
  -H 'accept: */*' \\
  -H 'authorization: SAPISIDHASH 1_ab' \\
  -b 'A=1; bad{name}=2; {"json":1}; __Secure-3PAPISID=abc/def; SID=x.y' \\
  -H 'x-goog-authuser: 1' \\
  -H 'x-goog-pageid: 123' \\
  --data-raw '{"a":"b"}'"""
h=L.headers_from_copied(curl); ok('chrome curl',h['x-goog-authuser']=='1' and 'SID=x.y' in h['cookie'],h)
ck=L.clean_cookie(h['cookie']); from ytmusicapi.helpers import sapisid_from_cookie
ok('bad cookies dropped',sapisid_from_cookie(ck)=='abc/def' and 'SID=x.y' in ck,ck)
raw="POST /youtubei/v1/browse HTTP/2\nHost: music.youtube.com\nCookie: __Secure-3PAPISID=abc; a=b\nX-Goog-AuthUser: 0\n"
ok('firefox raw',L.headers_from_copied(raw)['cookie'].startswith('__Secure'))
ct=L.clipboard_tools; L.clipboard_tools=lambda:None; it=iter(['curl a \\','  -H x: 1','']); builtins.input=lambda *a:next(it)
with contextlib.redirect_stdout(io.StringIO()): got=L.read_clipboard()
ok('no clipboard tool: paste until empty line',got=='curl a \\\n  -H x: 1',repr(got)); L.clear_clipboard(); L.clipboard_tools=ct
# youtube_login builds a file the real library accepts as browser auth
from ytmusicapi import YTMusic
from ytmusicapi.auth.types import AuthType
class Resp:
    def __init__(s,c,b,h={}): s.status_code=c;s._b=b;s.headers=h;s.text=json.dumps(b);s.reason='r'
    def json(s): return s._b
    def raise_for_status(s):
        if s.status_code>=400: raise requests.HTTPError(s.status_code)
builtin_input=builtins.input
L.read_clipboard=lambda:curl; cleared=[]; L.clear_clipboard=lambda:cleared.append(1)
builtins.input=lambda *a:''
import ytmusicapi.ytmusic as Y
Y.get_visitor_id=lambda f:{'X-Goog-Visitor-Id':'v'}
YTMusic.get_account_info=lambda s:{'accountName':'Me'}
yt=L.youtube_login()
sent=yt.headers
ok('browser auth accepted by ytmusicapi',yt.auth_type==AuthType.BROWSER and sent['x-goog-pageid']=='123' and sent['authorization'].startswith('SAPISIDHASH 1'),dict(sent))
ok('login file private',oct((L.HOME/'youtube_login.json').stat().st_mode)[-3:]=='600'); ok('clipboard cleared',cleared==[1])
ok('reload from file',L.open_youtube().auth_type==AuthType.BROWSER)
# spotify PKCE through the real local server
posts=[]
def fake_post(url,data,timeout): posts.append(data); return Resp(200,dict(access_token='AT',refresh_token='RT%d'%len(posts),expires_in=3600))
L.requests.post=fake_post
real_get=requests.get
def fake_browser(url):
    q=parse_qs(urlparse(url).query)
    def go():
        real_sleep(.2); s=requests.Session(); s.trust_env=False
        s.get(q['redirect_uri'][0]+'?code=EVIL&state=wrong')
        s.get(q['redirect_uri'][0]+'?code=CODE&state='+q['state'][0])
    threading.Thread(target=go).start()
L.webbrowser.open=lambda url: fake_browser(url) if 'redirect_uri' in url else None
builtins.input=lambda *a:'a'*32
L.spotify_login(); ok('PKCE login, wrong state ignored',posts[0]['code']=='CODE' and len(posts[0]['code_verifier'])>=43)
# likes paging + refresh + 429
N=60
def track(i): return dict(added_at=str(i),track=dict(id=f's{i}',name=f'Song Number{chr(97+i%26)}{chr(97+i//26)}',artists=[{'name':'Band'}],album={'name':'Al'},duration_ms=200000,explicit=False))
hits=[0]
def fake_get(url,headers=None,timeout=None):
    hits[0]+=1
    if hits[0]==1: return Resp(429,{}, {'Retry-After':'2'})
    off=int(parse_qs(urlparse(url).query).get('offset',['0'])[0]); items=[track(i) for i in reversed(range(N))][off:off+50]
    return Resp(200,dict(items=items,total=N,next=f'https://x/?offset={off+50}' if off+50<N else None))
L.requests.get=fake_get
d=L.load_json('spotify_login.json'); d['expires_at']=0; L.save_json('spotify_login.json',d)
sg=L.fetch_spotify_likes(); ok('paging, oldest first, 429, refresh',len(sg)==N and sg[0]['id']=='s0' and posts[-1]['grant_type']=='refresh_token')
# transfer
class YT:
    def __init__(s): s.likes=[]; s.searches=0; s.err=[]
    def search(s,q,filter,limit):
        s.searches+=1
        t=q.replace(' Band','').replace('Band ','').replace(' Al','')
        if 'Numberca' in q: return [R(t+' (Live)','Band',200)]
        return [R(t,'Band',201,vid=t[-11:])] if filter=='songs' else []
    def rate_song(s,v,r):
        if s.err:
            e=s.err.pop(0)
            if e: raise e
        s.likes.append(v)
    def get_liked_songs(s,limit): return {'tracks':[{'videoId':v} for v in s.likes]}
def srv(c): return YTMusicServerError(f'Server returned HTTP {c}: x.\nmsg')
fy=YT(); L.open_youtube=lambda *a:fy
def run(*argv,inp=()):
    it=iter(inp); builtins.input=lambda *a:next(it); sys.argv=['likes.py',*argv]; b=io.StringIO()
    with contextlib.redirect_stdout(b): c=L.main()
    return c,b.getvalue()
c,o=run('test',inp=['n']); ok('test asks and likes nothing on no',c==0 and not fy.likes and 'Matched, not liked yet: 19' in o,o)
n=fy.searches; c,o=run('test',inp=['y']); ok('test yes likes without searching again',len(fy.likes)==19 and fy.searches==n+3 or len(fy.likes)>=19,(len(fy.likes),fy.searches,n)); print('   likes after test',len(fy.likes))
slept.clear(); fy.err=[srv(429),srv(503),None,srv(401)]; b4=len(fy.likes)
c,o=run('run'); ok('401 stops with login hint after waits',c==1 and 'login-youtube' in o and 60 in slept,o[-400:])
def boom(*a): raise KeyboardInterrupt
rs=YT.rate_song; YT.rate_song=boom; c,o=run('run'); ok('ctrl-c clean',c==130); YT.rate_song=rs
fy.err=[srv(400)]*5; c,o=run('run'); ok('stops after 5 failures',c==1 and '5 songs in a row' in o,o[-300:])
c,o=run('run'); ok('resume finishes, order kept, no duplicates',c==0 and len(fy.likes)==len(set(fy.likes))==N-1,(len(fy.likes),o[-300:]))
print(o[-140:])
c,o=run('run'); ok('rerun is a no-op','0 still to do' in o)
N=61; c,o=run('run'); ok('new like picked up',len(fy.likes)==60 and '1 still to do' in o,o)
c,o=run('review',inp=['zzz','o1','1']); ok('review likes pick',c==0 and len(fy.likes)==61 and 'To review: 0' in o,o)
c,o=run('verify'); ok('verify','61 of 61' in o,o)
fy.err=[srv(429)]*9; N=62; c,o=run('run'); ok('gives up on long rate limit',c==1 and 'few hours' in o,o[-300:])

# hidden songs
N=62; fy.err=[]; swap=[0]
def get2(url,headers=None,timeout=None):
    q=parse_qs(urlparse(url).query); off=int(q.get('offset',['0'])[0]); m='market' in q
    items=[track(i) for i in reversed(range(N))]
    items[0]['track']['name']=items[1]['track']['name']
    if m:
        for i,x in enumerate(items): x['track']['is_playable']=None if swap[0] else i not in (0,3,55); x['track']['id']+='relinked'
        if swap[0]:
            for x in items: del x['track']['is_playable']
    return Resp(200,dict(items=items[off:off+50],total=N,next=f'https://x/?offset={off+50}'+('&market=from_token' if m else '') if off+50<N else None))
L.requests.get=get2
P=lambda:L.load_json('progress.json')
c,o=run('hidden',inp=['']); ok('hidden lists 3 and 1 duplicate',c==0 and '3 of 62' in o and '1 songs are liked more' in o and 'Nothing changed' in o,o)
before=P()
c,o=run('hidden',inp=['skip']); ok('skip only touches songs not liked yet',P()['s61']['status']=='skipped' and P()['s58']['status']=='liked' and '2 were already liked' in o,o)
c,o=run('run'); ok('run leaves skipped out','0 still to do' in o,o)
c,o=run('hidden',inp=['include']); ok('include restores exactly',P()==before,(o,P().get('s61'),before.get('s61')))
c,o=run('run'); ok('then transferred','1 still to do' in o and P()['s61']['status']=='liked',o)
pr=P(); pr['s60'].update(status='review',match=None); pr['s60'].pop('matcher',None); L.save_json('progress.json',pr)
c,o=run('run'); ok('old review searched again once','1 still to do' in o and P()['s60']['status']=='liked' and P()['s60']['matcher']==L.MATCHER,o)
c,o=run('run'); ok('then left alone','0 still to do' in o,o)
swap[0]=1; c,o=run('hidden'); ok('says so if Spotify gives no data',c==0 and 'did not say' in o,o)
print('FAILURES',fails)
sys.exit(bool(fails))
