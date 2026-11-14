// Narrow per-process function substitution. Never replace the complete system library.
static int g_az_on;
static pthread_mutex_t az_mu=PTHREAD_MUTEX_INITIALIZER;
static struct { id original, replacement; } az_libraries[32];
static unsigned az_count;
static IMP az_imps[128];
static unsigned az_imp_count;
static Class az_device_classes[64],az_function_classes[64];
static unsigned az_device_count,az_function_count;
static __thread unsigned az_depth;
static const char *az_original_path="/System/Library/Frameworks/MetalFX.framework/Resources/default.metallib";
static const char *az_patch_path=""; // Standalone injection requires explicit absolute patch path.

static dispatch_data_t az_read_checked(const char *path, const char *sha, size_t required_size) {
    int fd=open(path,O_RDONLY|O_NOFOLLOW);struct stat st;
    if(fd<0)return NULL;
    if(fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size!=(off_t)required_size){close(fd);return NULL;}
    void *bytes=malloc(required_size);size_t done=0;
    if(bytes)while(done<required_size){ssize_t n=read(fd,(char *)bytes+done,required_size-done);if(n<=0)break;done+=(size_t)n;}
    close(fd);char actual[65];
    if(done!=required_size){free(bytes);return NULL;}
    fm_hex(bytes,required_size,actual);
    if(strcmp(sha,actual)){free(bytes);return NULL;}
    dispatch_data_t data=dispatch_data_create(bytes,required_size,NULL,DISPATCH_DATA_DESTRUCTOR_DEFAULT);
    free(bytes);return data;
}
static id az_for_function(id library,id name) {
    if(!name)return nil;
    const char *s=((const char *(*)(id,SEL))objc_msgSend)(name,sel_registerName("UTF8String"));
    if(!s || strcmp(s,"luma_log_sum"))return nil;
    id replacement=nil;pthread_mutex_lock(&az_mu);
    for(unsigned i=0;i<az_count;i++)if(az_libraries[i].original==library){replacement=az_libraries[i].replacement;break;}
    pthread_mutex_unlock(&az_mu);return replacement;
}
static int az_owned_imp(IMP imp) {
    for(unsigned i=0;i<az_imp_count;i++)if(az_imps[i]==imp)return 1;
    return 0;
}
static void az_install(Class cls,SEL sel,IMP imp,const char *types) {
    if(!class_addMethod(cls,sel,imp,types))class_replaceMethod(cls,sel,imp,types);
    az_imps[az_imp_count++]=imp;
}
static void az_hook_functions(Class cls) {
    const char *names[]={"newFunctionWithName:","newFunctionWithName:constantValues:error:"};
    pthread_mutex_lock(&az_mu);
    for(unsigned i=0;i<az_function_count;i++)if(az_function_classes[i]==cls){pthread_mutex_unlock(&az_mu);return;}
    if(az_function_count==64){pthread_mutex_unlock(&az_mu);tlog("[auto-zero-fix] fallback: function class capacity");return;}
    az_function_classes[az_function_count++]=cls;
    for(unsigned k=0;k<2;k++) {
        SEL sel=sel_registerName(names[k]);Method m=class_getInstanceMethod(cls,sel);
        if(!m || az_owned_imp(method_getImplementation(m)))continue;
        if(az_imp_count>=128){tlog("[auto-zero-fix] fallback: hook capacity");break;}
        IMP old=method_getImplementation(m),imp;
        if(k==0)imp=imp_implementationWithBlock(^id(id me,id name){
            id lib=az_for_function(me,name);
            if(lib){
                id f=((id(*)(id,SEL,id))objc_msgSend)(lib,sel,name);
                if(f){tlog("[auto-zero-fix] substituted luma_log_sum fp32 function=%p",f);return f;}
                tlog("[auto-zero-fix] fallback: replacement function unavailable");
            }
            return ((id(*)(id,SEL,id))old)(me,sel,name);
        });
        else imp=imp_implementationWithBlock(^id(id me,id name,id values,void **error){
            id lib=az_for_function(me,name);
            if(lib){
                void *err=NULL;id f=((id(*)(id,SEL,id,id,void**))objc_msgSend)(lib,sel,name,values,&err);
                if(f){tlog("[auto-zero-fix] substituted luma_log_sum fp32 specialized function=%p",f);return f;}
                tlog("[auto-zero-fix] fallback: specialized function unavailable error=%p",err);
            }
            return ((id(*)(id,SEL,id,id,void**))old)(me,sel,name,values,error);
        });
        az_install(cls,sel,imp,method_getTypeEncoding(m));
    }
    pthread_mutex_unlock(&az_mu);
}
static void az_register(id device,id original) {
    if(!original)return;
    pthread_mutex_lock(&az_mu);
    for(unsigned i=0;i<az_count;i++)if(az_libraries[i].original==original){pthread_mutex_unlock(&az_mu);return;}
    pthread_mutex_unlock(&az_mu);
    dispatch_data_t source=az_read_checked(az_original_path,"da0225cc853c3dac172913805449a53057186e1beafeaac018f274977520be56",1314612);
    if(!source){tlog("[auto-zero-fix] fallback: unsupported system library SHA/size");return;}
    dispatch_release(source);
    const char *patch=getenv("CD_FX_AUTO_ZERO_LIBRARY");if(!patch)patch=az_patch_path;
    dispatch_data_t data=patch[0]=='/'?az_read_checked(patch,"ccdba2394a2d619712bbb118d9c90b07ef787a419048ff9ecf63a7a02b30d6fd",5122):NULL;
    if(!data){tlog("[auto-zero-fix] fallback: patch missing/corrupt");return;}
    void *err=NULL;
    id replacement=((id(*)(id,SEL,id,void**))objc_msgSend)(device,sel_registerName("newLibraryWithData:error:"),(id)data,&err);
    dispatch_release(data);
    if(!replacement){tlog("[auto-zero-fix] fallback: patch load rejected error=%p",err);return;}
    pthread_mutex_lock(&az_mu);
    for(unsigned i=0;i<az_count;i++)if(az_libraries[i].original==original){pthread_mutex_unlock(&az_mu);((void(*)(id,SEL))objc_msgSend)(replacement,sel_registerName("release"));return;}
    if(az_count==32){pthread_mutex_unlock(&az_mu);((void(*)(id,SEL))objc_msgSend)(replacement,sel_registerName("release"));tlog("[auto-zero-fix] fallback: library capacity");return;}
    // Bounded process-lifetime retention prevents stale library identities.
    ((id(*)(id,SEL))objc_msgSend)(original,sel_registerName("retain"));
    az_libraries[az_count].original=original;az_libraries[az_count++].replacement=replacement;
    pthread_mutex_unlock(&az_mu);
    az_hook_functions(object_getClass(original));
    tlog("[auto-zero-fix] armed system library=%p; only luma_log_sum, other functions original",original);
}
static void az_hook_device(Class cls) {
    if(!g_az_on)return;
    const char *names[]={"newLibraryWithFile:error:","newLibraryWithURL:error:"};
    pthread_mutex_lock(&az_mu);
    for(unsigned i=0;i<az_device_count;i++)if(az_device_classes[i]==cls){pthread_mutex_unlock(&az_mu);return;}
    if(az_device_count==64){pthread_mutex_unlock(&az_mu);tlog("[auto-zero-fix] fallback: device class capacity");return;}
    az_device_classes[az_device_count++]=cls;
    for(unsigned k=0;k<2;k++) {
        SEL sel=sel_registerName(names[k]);Method m=class_getInstanceMethod(cls,sel);
        if(!m || az_owned_imp(method_getImplementation(m)))continue;
        if(az_imp_count>=128){tlog("[auto-zero-fix] fallback: hook capacity");break;}
        IMP old=method_getImplementation(m);int url=(int)k;
        IMP imp=imp_implementationWithBlock(^id(id me,id path,void **error){
            unsigned depth=az_depth++;
            id result=((id(*)(id,SEL,id,void**))old)(me,sel,path,error);
            if(!depth && result && path){
                id string=url?((id(*)(id,SEL))objc_msgSend)(path,sel_registerName("path")):path;
                const char *p=string?((const char *(*)(id,SEL))objc_msgSend)(string,sel_registerName("UTF8String")):NULL;
                if(p && !strcmp(p,az_original_path))az_register(me,result);
            }
            az_depth=depth;return result;
        });
        az_install(cls,sel,imp,method_getTypeEncoding(m));
    }
    pthread_mutex_unlock(&az_mu);
}
