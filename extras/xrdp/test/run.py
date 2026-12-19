# AVIX: проверка вставки папок (см. test-folders.sh). Копирование через Thunar — только если он запущен (DISPLAY).
import os,struct,subprocess,sys,time,signal,shutil,random,filecmp
R=os.path.join(os.environ.get('AVIX_TEST_DIR') or os.path.expanduser('~/.cache'),'avix-cliptest'); assert not os.path.exists(R)
os.makedirs(R+'/ctl'); os.makedirs(R+'/home'); M=R+'/home/mnt/.clipboard'; here=os.path.dirname(os.path.abspath(__file__)); p=None; bad=0
def ok(n,c,x=''):
    global bad; bad+=not c; print(('ОК    ' if c else 'ОШИБКА'),n,x,flush=True)
def put(items):  # (имя у клиента, настоящий путь или None, папка?)
    global p
    raw=struct.pack('<I',len(items))
    for n,src,d in items:
        sz=0 if d else os.path.getsize(src); u=n.encode('utf-16le'); assert len(u)<=518
        raw+=struct.pack('<I32xI16xQII',0x44,0x10 if d else 0x20,0,sz>>32,sz&0xffffffff)+u.ljust(520,b'\0')
    open(R+'/ctl/raw','wb').write(raw); open(R+'/ctl/paths','w').write(''.join((s or '/nonexistent')+'\n' for _,s,_ in items))
    L=R+'/ctl/list'
    if os.path.exists(L): os.remove(L)
    if p is None: p=subprocess.Popen([os.environ['FAKE_CLIENT'],R+'/ctl'],env={**os.environ,'HOME':R+'/home'},stdout=open(R+'/log','w'),stderr=subprocess.STDOUT)
    else: p.send_signal(signal.SIGUSR1)
    for _ in range(400):
        if os.path.exists(L): break
        time.sleep(.02)
    h,*l=open(L).read().rstrip('\n').split('\n'); return h,[x.removeprefix('file://'+M+'/') for x in l if x]
def walk(top):  # как Mac: папка, затем содержимое
    b=os.path.dirname(top); out=[(os.path.basename(top),top,True)]
    for d,ds,fs in os.walk(top):
        for x in ds: out.append((os.path.relpath(d+'/'+x,b).replace('/','\\'),d+'/'+x,True))
        for x in fs: out.append((os.path.relpath(d+'/'+x,b).replace('/','\\'),d+'/'+x,False))
    return out
def same(a,b): return subprocess.run(['diff','-r',a,b],capture_output=True).returncode==0
def cp(names):
    D=R+'/dst'; shutil.rmtree(D,ignore_errors=True); os.mkdir(D); t=time.time()
    r=subprocess.run(['timeout','60','cp','-r',*[M+'/'+n for n in names],D],capture_output=True,text=True); return D,r,time.time()-t
try:
    S=R+'/src'; P=S+'/Проект v1 (тест)'; os.makedirs(P+'/под папка/глубже/ещё'); os.mkdir(P+'/пустая'); w=lambda f,b: open(f,'wb').write(b)
    w(P+'/а.txt',b'hello'); w(P+'/ноль',b''); w(P+'/под папка/глубже/ещё/данные.bin',os.urandom(3_000_001)); w(S+'/один.txt','привет'.encode())
    h,l=put(walk(P)); ok('список: одна папка',h=='0 0 SAME' and l==['Проект v1 (тест)'],h); D,r,_=cp(l); ok('вложенные, пустые, русские имена',r.returncode==0 and same(P,D+'/'+l[0]),r.stderr[:200])
    w(P+'/а.txt',b'HELLO, changed'); os.rename(P+'/ноль',P+'/новый'); h,l=put(walk(P)[::-1]); D,r,_=cp(l); ok('та же папка сразу ещё раз, изменена; порядок обратный',l==['Проект v1 (тест)'] and r.returncode==0 and same(P,D+'/'+l[0]),r.stderr[:200])
    h,l=put([('один.txt',S+'/один.txt',False)]); D,r,_=cp(l); ok('обычный файл',l==['один.txt'] and same(S+'/один.txt',D+'/один.txt'),r.stderr[:200]); ok('прежняя папка убрана',os.listdir(M)==['один.txt'])
    h,l=put([('один.txt',S+'/один.txt',False)]+walk(P)+[('два.txt',S+'/один.txt',False)]); D,r,_=cp(l); ok('файлы и папка вместе',len(l)==3 and r.returncode==0 and same(P,D+'/Проект v1 (тест)') and same(S+'/один.txt',D+'/два.txt'),r.stderr[:200])
    f=S+'/один.txt'; h,l=put([(n,f,False) for n in ('..\\зло','a\\..\\..\\зло','..','\\abs','/etc/x','a\\\\b','хвост\\','стр\nока','a/b')]+[('хороший',f,False),('без_записи\\файл',f,False)]); ok('опасные имена отброшены',sorted(l)==['без_записи','хороший'] and sorted(os.listdir(M))==['без_записи','хороший'] and os.listdir(M+'/без_записи')==['файл'],l)
    B=S+'/много'; n=0
    for i in range(60):
        os.makedirs(f'{B}/d{i}/s')
        for j in range(50): w(f'{B}/d{i}/s/f{j}',os.urandom(random.randrange(1,9000))); n+=1
    h,l=put(walk(B)); D,r,t=cp(l); ok(f'{n} файлов',l==['много'] and r.returncode==0 and same(B,D+'/много'),f'{t:.1f} с')
    big=S+'/big'; os.mkdir(big); w(big+'/200M',os.urandom(200<<20)); 
    with open(big+'/5G','wb') as g: g.truncate(5<<30); g.seek((5<<30)-9); g.write(b'the-end-!')
    h,l=put(walk(big)); D=R+'/dst'; shutil.rmtree(D); os.mkdir(D); t=time.time(); shutil.copyfile(M+'/big/200M',D+'/200M'); ok('200 МБ внутри папки',filecmp.cmp(big+'/200M',D+'/200M',False),f'{time.time()-t:.1f} с')
    with open(M+'/big/5G','rb') as g: g.seek(-9,2); ok('файл 5 ГБ: размер и конец',os.path.getsize(M+'/big/5G')==5<<30 and g.read()==b'the-end-!')
    if os.environ.get('DISPLAY'):
        h,l=put(walk(P)); D=R+'/dst'; shutil.rmtree(D); os.mkdir(D); from pathlib import Path
        subprocess.run(['gdbus','call','--session','--dest','org.xfce.FileManager','--object-path','/org/xfce/FileManager','--method','org.xfce.FileManager.CopyInto',R,str([Path(M+'/'+l[0]).as_uri()]),Path(D).as_uri(),os.environ['DISPLAY'],''],stdout=subprocess.DEVNULL)
        for _ in range(50):
            time.sleep(.2)
            if same(P,D+'/'+l[0]): break
        ok('вставка через файловый менеджер Thunar',same(P,D+'/'+l[0]))
    ok('программа жива',p.poll() is None)
    p.terminate(); p.wait(10); p=None
    # ---- из AVIX к клиенту
    from urllib.parse import quote
    def out(sel,eol='\r\n'):
        D=R+'/dst'; shutil.rmtree(D,ignore_errors=True); os.mkdir(D)
        open(R+'/uris','w',newline='').write(''.join('file://'+quote(x)+eol for x in sel))
        r=subprocess.run(['timeout','30',os.environ['FAKE_CLIENT'],'out',R+'/uris',D],env={**os.environ,'HOME':R+'/home'},capture_output=True,text=True)
        return r.returncode,[x.split(' ',3) for x in r.stdout.splitlines() if x[:2] in ('D ','F ')],r.stdout+r.stderr,D
    N=os.path.basename(P)
    c,l,t,D=out([P]); ok('наружу: папка целиком',c==0 and same(P,D+'/'+N),f'{c} {t[-300:]}' if c else '')
    ok('наружу: сначала папка, потом её файлы; время файлов',l[0][0]=='D' and l[0][3]==N and all(int(x[2])==int(os.stat(S+'/'+x[3].replace('\\','/')).st_mtime) for x in l))
    c,l,t,D=out([P+'/',S+'/один.txt']); ok('наружу: папка с «/» в конце и файл',c==0 and same(P,D+'/'+N) and same(S+'/один.txt',D+'/один.txt'),c)
    c,l,t,D=out([S+'/один.txt'],'\n'); ok('наружу: один файл',c==0 and len(l)==1 and same(S+'/один.txt',D+'/один.txt'),c)
    tm=time.time(); c,l,t,D=out([B]); ok(f'наружу: {n} файлов',c==0 and same(B,D+'/много'),f'{time.time()-tm:.1f} с')
    c,l,t,D=out([big]); good=c==0 and filecmp.cmp(big+'/200M',D+'/big/200M',False) and os.path.getsize(D+'/big/5G')==5<<30
    if good:
        with open(D+'/big/5G','rb') as g: g.seek(-9,2); good=g.read()==b'the-end-!'
    ok('наружу: 200 МБ и конец файла 5 ГБ',good,c)
    L=S+'/ссылки'; os.makedirs(L+'/д'); w(L+'/ф',b'data'); w(S+'/снаружи',b'ext'); w(L+'/обр\\атная',b'x'); os.mkfifo(L+'/канал')
    for a,b in (('ф','ссылка'),('../снаружи','вверх'),('.','круг'),('нет','битая'),('круг2','круг2')): os.symlink(a,L+'/'+b)
    c,l,t,D=out([L]); got=sorted(os.listdir(D+'/ссылки')) if c==0 else []; ok('наружу: ссылки, каналы, запрещённые имена',got==['вверх','д','ссылка','ф'] and open(D+'/ссылки/вверх').read()=='ext' and open(D+'/ссылки/ссылка').read()=='data',f'{c} {got}')
    os.symlink(R+'/home/mnt/.clipboard/x',R+'/home/наклипборд'); w(R+'/home/обычный',b'1'); tm=time.time(); c,l,t,D=out([R+'/home']); tm=time.time()-tm
    ok('наружу: папка с диском буфера внутри не зависает',c==0 and os.listdir(D+'/home')==['обычный'] and tm<10,f'{c} {tm:.1f} с')
    deep=S+'/глубоко'; q=deep+''.join('/длинное имя папки %02d'%k for k in range(14)); os.makedirs(q); w(deep+'/ок',b'1')
    LN='п'*110; os.makedirs(S+'/'+LN+'/'+'к'*110); w(S+'/'+LN+'/'+'к'*110+'/ф',b'path over 255 bytes')
    c,l,t,D=out([deep,S+'/'+LN]); ok('наружу: длинные пути',c==0 and same(S+'/'+LN,D+'/'+LN) and os.path.exists(D+'/глубоко/ок') and all(len(x[3].encode('utf-16le'))<=518 for x in l) and 'too long' in t,c)
    hu=S+'/огромная'; os.mkdir(hu)
    for k in range(20001): open(f'{hu}/{k}','w').close()
    c,l,t,D=out([S+'/один.txt',hu]); ok('наружу: больше 20000 файлов — отказ целиком',c==0 and 'ОТКАЗ' in t and not l and not os.listdir(D),c)
    c,l,t,D=out([S+'/нет такого']); ok('наружу: несуществующий файл',c==0 and not l,c)
finally:
    if p: p.terminate(); p.wait(10)
    print('--- журнал'); print(open(R+'/log').read()[-1800:]); subprocess.run(['fusermount3','-uq',R+'/home/mnt']); 
    if not os.path.ismount(R+'/home/mnt'): shutil.rmtree(R)
    print('ИТОГ ошибок:',bad)
sys.exit(1 if bad else 0)
