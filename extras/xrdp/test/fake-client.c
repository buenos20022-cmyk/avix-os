/* AVIX: проверка вставки файлов и папок из буфера RDP без RDP: настоящие chansrv_fuse, chansrv_xfs и clipboard_file,
 * вместо клиента — эта программа. Запускает test-folders.sh */
#if defined(HAVE_CONFIG_H)
#include <config_ac.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include "arch.h"
#include "parse.h"
#include "os_calls.h"
#include "log.h"
#include "chansrv_config.h"
#include "clipboard_common.h"
#include "clipboard_file.h"
#include "chansrv_fuse.h"
#include "ms-rdpeclip.h"
#include "string_calls.h"
/* FROM clipboard.c */
unsigned int
clipboard_in_utf16_le_as_utf8(struct stream *s, char *text,
                              unsigned int num_chars)
{
    char *orig_p = s->p;
    unsigned int needed_chars;

    if ((num_chars < 1) || (text == 0))
    {
        return 0;
    }

    needed_chars = in_utf16_le_terminated_as_utf8(s, text, num_chars);
    if (needed_chars > num_chars)
    {
        LOG(LOG_LEVEL_WARNING, "UTF-16 string was truncated on input");
    }
    return s->p - orig_p;
}
int g_cliprdr_chan_id; struct clip_s2c g_clip_s2c; struct clip_c2s g_clip_c2s; struct config_chansrv *g_cfg;
static volatile int reload=1, quit; static char req[64]; static int have; static char **paths; static int np;
static void hu(int s){reload=1;} static void ht(int s){quit=1;}
static int outmode; static unsigned char *msg; static int msgn;
int send_channel_data(int c,const char*d,int n){ if(outmode){msg=realloc(msg,n);memcpy(msg,d,n);msgn=n;return 0;} if(have){fprintf(stderr,"2 requests at once\n");abort();} memcpy(req,d,n>64?64:n);have=1;return 0;}
static void answer(void){ unsigned *u=(unsigned*)(req+8); unsigned id=u[0],ix=u[1],lo=u[3],hi=u[4],want=u[5]; have=0;
 struct stream*s; make_stream(s); init_stream(s,want+16); out_uint32_le(s,id);
 int fd= ix<(unsigned)np?open(paths[ix],O_RDONLY):-1; int n=fd<0?-1:pread(fd,s->p,want,((long long)hi<<32)|lo); if(fd>=0)close(fd);
 if(n>0)s->p+=n; s_mark_end(s); s->p=s->data; clipboard_process_file_response(s,n<0?CB_RESPONSE_FAIL:CB_RESPONSE_OK); free_stream(s);}
static void load(const char*dir){ char fn[600]; FILE*f; long n; char line[4096]; static char l1[1<<20],l2[1<<20];
 np=0; paths=realloc(paths,70000*sizeof(char*)); snprintf(fn,600,"%s/paths",dir); f=fopen(fn,"r"); while(fgets(line,4096,f)){line[strcspn(line,"\n")]=0;paths[np++]=strdup(line);} fclose(f);
 snprintf(fn,600,"%s/raw",dir); f=fopen(fn,"rb"); fseek(f,0,SEEK_END); n=ftell(f); rewind(f); struct stream*s; make_stream(s); init_stream(s,(int)n); if(fread(s->data,1,n,f)!=(size_t)n)abort(); fclose(f); s->end=s->data+n;
 xfuse_clip_list_changed(); int r=clipboard_c2s_in_files(s,l1,sizeof l1,"file://",1); s->p=s->data; int r2=clipboard_c2s_in_files(s,l2,sizeof l2,"file://",0);
 free_stream(s); snprintf(fn,600,"%s/list.tmp",dir); f=fopen(fn,"w"); fprintf(f,"%d %d %s\n%s\n",r,r2,strcmp(l1,l2)?"DIFF":"SAME",l1); fclose(f); char g[600]; snprintf(g,600,"%s/list",dir); rename(fn,g);}
/* ---- копирование из AVIX: список (text/uri-list) из файла, ответы раскладываются в папку dst, как это делает клиент */
static unsigned u32(const unsigned char*p){return p[0]|p[1]<<8|p[2]<<16|(unsigned)p[3]<<24;}
static int ask(int ix,int fl,long long off,int want){ struct stream*s; make_stream(s); init_stream(s,64); out_uint32_le(s,77); out_uint32_le(s,ix); out_uint32_le(s,fl);
 out_uint32_le(s,(unsigned)off); out_uint32_le(s,(unsigned)(off>>32)); out_uint32_le(s,want); out_uint32_le(s,0); s_mark_end(s); s->p=s->data; msgn=0; clipboard_process_file_request(s,0); free_stream(s);
 if(msgn<12||u32(msg+8)!=77)return -2; return (msg[2]&CB_RESPONSE_FAIL)?-1:(int)u32(msg+4)-4;}
static int out(const char*uris,const char*dst){ outmode=1; FILE*f=fopen(uris,"rb"); static char b[1<<20]; int n=fread(b,1,sizeof b,f); fclose(f);
 clipboard_send_data_response_for_file(b,n); if(msg[2]&CB_RESPONSE_FAIL){printf("ОТКАЗ\n");return 0;}
 int cnt=u32(msg+8); if(u32(msg+4)!=(unsigned)cnt*592+4||msgn<12+cnt*592){printf("плохая длина\n");return 1;} unsigned char*l=malloc(cnt*592+1); memcpy(l,msg+12,cnt*592);
 for(int i=0;i<cnt;i++){ unsigned char*e=l+i*592; int dir=(u32(e+36)&16)!=0; long long sz=((long long)u32(e+64)<<32)|u32(e+68); long long ft=((long long)u32(e+60)<<32)|u32(e+56);
  char name[1100],full[4096]; struct stream st; memset(&st,0,sizeof st); st.data=st.p=(char*)e+72; st.size=520; st.end=st.data+520; in_utf16_le_terminated_as_utf8(&st,name,sizeof name);
  printf("%s %lld %lld %s\n",dir?"D":"F",sz,ft/10000000LL-11644473600LL,name); for(char*p=name;*p;p++)if(*p=='\\')*p='/'; snprintf(full,sizeof full,"%s/%s",dst,name);
  if(dir){ if(mkdir(full,0755))return 3; if(ask(i,2,0,10)!=-1)return 4; continue; }
  if(ask(i,1,0,8)!=8||(((long long)u32(msg+16)<<32)|u32(msg+12))!=sz)return 5;
  int fd=open(full,O_CREAT|O_EXCL|O_WRONLY,0644); if(fd<0)return 6; long long off=sz>(1LL<<30)?sz-9:0; ftruncate(fd,sz);
  while(off<sz){ int r=ask(i,2,off,1<<20); if(r<=0)return 7; if(pwrite(fd,msg+12,r,off)!=r)return 8; off+=r; } close(fd); }
 return 0;}
int main(int c,char**v){ g_init("h"); struct log_config*lc=log_config_init_for_console(LOG_LEVEL_WARNING,NULL); log_start_from_param(lc);
 g_cfg=calloc(1,sizeof*g_cfg); g_cfg->enable_fuse_mount=1; g_cfg->file_umask=077; g_cfg->fuse_mount_name=strdup("mnt");
 signal(SIGUSR1,hu); signal(SIGTERM,ht); if(xfuse_init()){fprintf(stderr,"init fail\n");return 1;}
 if(c>3&&!strcmp(v[1],"out")){ int r=out(v[2],v[3]); fflush(stdout); xfuse_deinit(); return r; }
 while(!quit){ if(reload){reload=0;load(v[1]);} if(have){answer();continue;} tintptr o[8]; int n=0,t=200; xfuse_get_wait_objs(o,&n,&t); g_obj_wait(o,n,0,0,t>200?200:t); xfuse_check_wait_objs(); }
 xfuse_deinit(); return 0;}
