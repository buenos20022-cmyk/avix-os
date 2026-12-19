import os,subprocess,time,tempfile,filecmp,shutil,sys
T=tempfile.mkdtemp(dir='/var/tmp'); S=T+'/src'; D=T+'/dst'; os.makedirs(S); os.makedirs(D)
bad=0
def ok(c,m):
    global bad; print(('OK   ' if c else 'ОШИБКА ')+m,flush=True); bad+=not c
def blob(p,mb):
    with open(p,'wb') as f:
        for _ in range(mb): f.write(os.urandom(1<<20))
def same(a,b):
    if os.path.isfile(a): return os.path.isfile(b) and filecmp.cmp(a,b,False)
    c=sorted(os.listdir(a)); return os.path.isdir(b) and c==sorted(os.listdir(b)) and all(same(a+'/'+x,b+'/'+x) for x in c)
def uri(p): return p
def call(src,dst):
    return subprocess.run(['gdbus','call','--session','-d','org.xfce.FileManager','-o','/org/xfce/FileManager','-m','org.xfce.FileManager.CopyTo','',str([src]),str([dst]),os.environ['DISPLAY'],''],capture_output=True,text=True)
def left(d): return [x for r,ds,fs in os.walk(d) for x in ds+fs if 'avix-copy' in x or 'partial' in x]
def watch(dst,done,t=40):
    """ждёт готовности, по пути запоминает, был ли dst виден неготовым и была ли скрытая копия"""
    early=hidden=False; e=time.time()+t; d=os.path.dirname(dst)
    while time.time()<e:
        n=os.listdir(d); vis=os.path.basename(dst) in n
        hid=any('avix-copy' in x or 'partial' in x for x in n); hidden|=hid
        if vis:
            if not done(): early=True
            elif not hid: return early,hidden,True
        time.sleep(0.002)
    return early,hidden,False
# как в эталоне (overlay/etc/xdg/xfce4/.../thunar.xml); Thunar 4.16 этой настройки не знает и обходится правкой
subprocess.run(['xfconf-query','-c','thunar','-p','/misc-transfer-use-partial','-n','-t','string','-s','THUNAR_USE_PARTIAL_MODE_ALWAYS'],check=True)
p=subprocess.Popen(['thunar','--daemon'],stderr=subprocess.PIPE); time.sleep(3)
os.makedirs(S+'/Папка/глубже/ещё'); blob(S+'/Папка/a.bin',120); blob(S+'/Папка/глубже/б.bin',60); open(S+'/Папка/глубже/ещё/x.txt','w').write('x'); os.makedirs(S+'/Папка/пустая')
os.symlink('a.bin',S+'/Папка/link')
def full(d): return lambda: os.path.isdir(d) and same(S+'/Папка',d)
size=lambda p:os.path.getsize(p) if os.path.exists(p) else -1
r=call(S+'/Папка',D+'/Папка'); ok(r.returncode==0,'вызов Thunar '+r.stderr.strip())
e,h,f=watch(D+'/Папка',lambda:size(D+'/Папка/a.bin')==120<<20 and size(D+'/Папка/глубже/б.bin')==60<<20 and os.path.exists(D+'/Папка/глубже/ещё/x.txt'))
ok(f and same(S+'/Папка',D+'/Папка'),'папка скопирована целиком'); ok(h and not e,'папка видна только готовой'); ok(os.path.islink(D+'/Папка/link'),'ссылка осталась ссылкой')
blob(S+'/один.bin',150); call(S+'/один.bin',D+'/один.bin')
e,h,f=watch(D+'/один.bin',lambda:size(D+'/один.bin')==150<<20)
ok(f and same(S+'/один.bin',D+'/один.bin'),'файл скопирован'); print('     файл: виден неготовым =',e,', скрытая копия =',h); SINGLE=(h and not e)
if os.environ.get('SINGLE','1')=='1': ok(SINGLE,'файл виден только готовым')
# слияние с существующей папкой: прежние файлы целы
os.makedirs(D+'/м/Слияние'); open(D+'/м/Слияние/мой.txt','w').write('мой'); os.makedirs(S+'/Слияние'); blob(S+'/Слияние/нов.bin',5)
call(S+'/Слияние',D+'/м/Слияние'); time.sleep(2)
ok(open(D+'/м/Слияние/мой.txt').read()=='мой' and same(S+'/Слияние/нов.bin',D+'/м/Слияние/нов.bin'),'слияние: старое цело, новое добавлено')
# копия рядом с оригиналом: либо готовая копия, либо вопрос «Заменить?» (так же ведёт себя Thunar из Ubuntu)
n0=set(os.listdir(S)); call(S+'/Слияние',S+'/Слияние'); time.sleep(3); new=set(os.listdir(S))-n0
asks='Confirm to replace' in subprocess.run(['xwininfo','-root','-tree'],capture_output=True,text=True).stdout
ok((len(new)==1 and not list(new)[0].startswith('.') and same(S+'/Слияние',S+'/'+list(new)[0])) or (not new and asks),'копия рядом: '+(str(new) if new else 'вопрос о замене')); ok(os.path.getsize(S+'/Слияние/нов.bin')==5<<20,'оригинал цел')
# имя заняли во время копирования
os.makedirs(D+'/гонка'); call(S+'/Папка',D+'/гонка/Папка'); e=time.time()+10
while time.time()<e and not left(D+'/гонка'): time.sleep(0.002)
os.makedirs(D+'/гонка/Папка'); open(D+'/гонка/Папка/чужое','w').write('1')
e=time.time()+30
while time.time()<e and left(D+'/гонка'): time.sleep(0.05)
n=os.listdir(D+'/гонка'); oth=[x for x in n if x!='Папка']
ok(os.listdir(D+'/гонка/Папка')==['чужое'] and len(oth)==1 and same(S+'/Папка',D+'/гонка/'+oth[0]),'занятое имя не затёрто: '+str(n)); ok(len(oth)==1 and not oth[0].startswith('.'),'вторая папка не скрытая')
ok(not left(T),'скрытых остатков нет '+str(left(T))); ok(p.poll() is None,'Thunar жив')
# отмена посреди копирования: процесс прерван — под настоящим именем ничего неполного
os.makedirs(D+'/обрыв'); call(S+'/Папка',D+'/обрыв/Папка'); e=time.time()+10
while time.time()<e and not left(D+'/обрыв'): time.sleep(0.002)
p.kill(); p.wait(); ok(not os.path.exists(D+'/обрыв/Папка'),'обрыв: неполной папки под настоящим именем нет')
p.terminate(); shutil.rmtree(T); print('ошибок',bad); sys.exit(bool(bad))
