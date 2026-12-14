/* Alpine dusk, the default AI OS wallpaper. Offline build on macOS:
 * cc -O3 scripts/sundown.c -o /tmp/sundown -lm && /tmp/sundown >/tmp/dusk.bmp
 * sips -s format jpeg -s formatOptions 94 /tmp/dusk.bmp --out sundown.jpg
 * No rendering runs on the guest. Coordinates increase down the image. */
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { double r,g,b; } Color;
enum { W=1728, H=1152 };
static Color image[H][W];
static double clamp(double a) { return fmin(1., fmax(0.,a)); }
static double smooth(double a) { a=clamp(a); return a*a*(3-2*a); }
static double mix(double u,double v,double a) { return u+(v-u)*a; }
static Color blend(Color a,Color b,double f) {
    return (Color){mix(a.r,b.r,f),mix(a.g,b.g,f),mix(a.b,b.b,f)};
}
static double rand2(int x,int y) {
    uint32_t h=x*0xb5297a4du+y*0x68e31da4u;
    h^=h>>16; h*=0x7feb352du; h^=h>>15; h*=0x846ca68bu; h^=h>>16;
    return h/4294967295.;
}
static double noise(double x,double y) {
    int i=floor(x),j=floor(y);
    double u=smooth(x-i),v=smooth(y-j);
    return mix(mix(rand2(i,j),rand2(i+1,j),u),
               mix(rand2(i,j+1),rand2(i+1,j+1),u),v);
}
static double ridge(double x, double z) {
    double v=0, amp=1;
    for (int i=0; i<8; i++) {
        v+=amp*(fabs(noise(x,z)-.5)-.205);
        amp*=.53;
        double t=x;
        x=1.96*x+.45*z+4.12; z=1.96*z-.45*t+1.111;
    }
    return v;
}
static void sky(void) {
    for(int j=0;j<H;j++) for(int i=0;i<W;i++){
        double x=i/(double)W,y=j/(double)H;
        double glow=exp(-3.4*(x-.27)*(x-.27));
        double f=y+.07*glow+.014*sin(x*5+y*6);
        Color c=blend((Color){17,33,64},(Color){89,129,187},smooth(f/.44));
        c=blend(c,(Color){171,180,220},smooth((f-.23)/.28));
        c=blend(c,(Color){255,169,146},glow*smooth((f-.32)/.25));
        c=blend(c,(Color){255,219,177},glow*smooth((f-.475)/.145));
        double mist=ridge(3*x,34*y+x);
        c=blend(c,(Color){255,212,185},clamp((mist+.1)*.45)*smooth((f-.2)*4));
        double star=rand2(i,j);
        if(star>.99925) c=blend(c,(Color){244,251,255},(.22+.75*rand2(j,i))*clamp(1.1-y*3));
        image[j][i]=c;
    }
}
/* Project successive contours of each mountain face, shading by the
 * local slope and fading distant terrain through layers of valley mist. */
static void mountain(int n, const double *heights, Color shadow, Color sun, Color fog) {
    double prev[W]={0};
    for(int z=-42;z<=630;z++) {
        double last=0,t=z/(double)H;
        for(int i=0;i<W;i++){
            double x=i/(double)W+.19*t;
            double u=clamp(x)*12;
            int k=fmin(11,floor(u));
            double crest=mix(heights[k],heights[k+1],u-k);
            double rough=ridge(x*10+n*41,t*4.8+n*17);
            double y=crest+(.095+.018*n)*rough+fabs(t)*1.25;
            double slope=clamp(.13+(y-last)*W*-.68);
            last=y;
            int from=fmax(0,prev[i]*H), to=fmin(H,y*H);
            if(z>-42 && to>from){
                double snow=smooth((.45-y)*12+rough*2.4);
                Color face=blend(shadow,sun,slope*(.12+.88*snow));
                face=blend(face,(Color){255,181,151},snow*slope*smooth((.355-y)*14));
                double haze=smooth((y-.375)*2.75);
                face=blend(face,fog,haze*.87);
                for(int j=from;j<to;j++)image[j][i]=face;
            }
            prev[i]=y;
        }
    }
}
static void hills(int n,double left,double middle,double right,Color dark,Color air) {
    for(int i=0;i<W;i++){
        double x=i/(double)W;
        double y=mix(mix(left,middle,x),mix(middle,right,x),x);
        y+=.062*ridge(x*4,n*13.1)+.017*sin(16*x+n*3.6);
        y-=pow(rand2(i/2,n),4)*.002*n;
        for(int j=(int)(y*H);j<H;j++){
            double f=smooth((j/(double)H-y)*3.5);
            image[j][i]=blend(dark,air,f);
        }
    }
}
static uint8_t channel(double x) {return (uint8_t)(255*clamp((x+.5)/255));}
int main(void) {
    sky();
    mountain(0,(double[]){.43,.48,.46,.51,.46,.47,.44,.47,.42,.44,.39,.39,.36},
        (Color){127,129,176},(Color){248,210,213},(Color){250,183,167});
    mountain(1,(double[]){.43,.44,.53,.565,.50,.435,.46,.362,.41,.31,.395,.43,.40},
        (Color){72,92,143},(Color){238,222,224},(Color){194,164,186});
    mountain(2,(double[]){.67,.64,.622,.61,.54,.495,.443,.364,.239,.361,.40,.35,.44},
        (Color){34,58,103},(Color){193,207,231},(Color){138,151,192});
    hills(1,.45,.87,.55,(Color){48,73,119},(Color){142,143,184});
    hills(2,.57,.86,.68,(Color){30,54,93},(Color){101,119,161});
    hills(3,.80,.88,.54,(Color){20,42,79},(Color){61,83,128});
    hills(4,.685,1.08,.747,(Color){13,29,56},(Color){32,52,88});
    hills(5,.99,.91,.71,(Color){9,22,44},(Color){9,17,33});
    /* Uncompressed 24-bit BMP, little endian and a four-byte aligned stride. */
    uint8_t header[54]={'B','M',[10]=54,[14]=40,[26]=1,[28]=24};
    uint32_t size=W*H*3+54,w=W,h=H;
    memcpy(header+2,&size,4); memcpy(header+18,&w,4); memcpy(header+22,&h,4);
    fwrite(header,1,54,stdout);
    for(int j=H-1;j>=0;j--)for(int i=0;i<W;i++){
        Color c=image[j][i];
        double grain=4.5*(rand2(i+7,j)-.5);
        putchar(channel(c.b+grain)); putchar(channel(c.g+grain)); putchar(channel(c.r+grain));
    }
    return ferror(stdout);
}
