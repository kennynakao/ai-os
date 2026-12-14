// Offline mesh renderer for scripts/render-ring.py. No runtime 3D dependencies.
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <vector>

constexpr int size = 192, samples = 3, side = size * samples;
constexpr int around = 288, across = 112;
constexpr double tau = 6.283185307179586;
using std::cos;
using std::sin;

struct Vec {
    double x, y, z;
    Vec operator+(Vec p) const { return {x+p.x, y+p.y, z+p.z}; }
    Vec operator-(Vec p) const { return {x-p.x, y-p.y, z-p.z}; }
    Vec operator*(double a) const { return {x*a, y*a, z*a}; }
    double dot(Vec p) const { return x*p.x + y*p.y + z*p.z; }
    Vec cross(Vec p) const { return {y*p.z-z*p.y, z*p.x-x*p.z, x*p.y-y*p.x}; }
    Vec unit() const { return *this * (1/std::sqrt(dot(*this))); }
};
struct Vertex { Vec pos, color; };
struct Pixel { Vec color{}; double depth = -10; };

Vec ring(double u, double v, double time) {
    // Half a turn around each of three lobes. Compensate the section's
    // parameter at the seam so both the mesh and its normal close exactly.
    const double flow = 3*u-time;
    const double twist = flow*.5 + .18*sin(flow+time*2);
    const double section = v+.5*(u-time);
    double a = .584*cos(section), b = .326*sin(section);
    double r = .964+.055*cos(flow) + a*cos(twist)-b*sin(twist);
    double z = .146*sin(flow)+.073*cos(2*u+time) + a*sin(twist)+b*cos(twist);
    const double tilt = .43+.15*sin(time), roll = -.4+.15*cos(time);
    double x = r*cos(u), y = r*sin(u)*cos(tilt)-z*sin(tilt);
    return {x*cos(roll)-y*sin(roll), x*sin(roll)+y*cos(roll),
            r*sin(u)*sin(tilt)+z*cos(tilt)};
}

double band(double a) { return std::exp(-a*a); }
Vec studio(Vec p, Vec n) {
    // Three soft light cards reflected in polished silver and a dim cavity.
    const double rim = std::pow(1-std::abs(n.z),3);
    double horizon = n.y + .39*n.x - .09*p.x;
    double l = 70 + 54*(1+horizon) + 28*n.z + 65*rim;
    l += 84*band((horizon-.43)/.218) - 77*band((horizon+.31)/.22);
    l += 80*band((horizon+.77)/.14) + 36*band((n.x-.67)/.16);
    const double cavity = std::clamp((p.x*p.x+p.y*p.y+.4*p.z)*.62, 0., 1.);
    l *= .54+.46*cavity;
    Vec chrome = {l*.96, l*.98, l};
    return chrome + Vec{-9,13,36}*band((n.x+.46)/.52)
                  + Vec{17,1,39}*band((n.x-.58)/.54)
                  + Vec{17,7,2}*band((horizon-.09)/.16);
}

double edge(Vec a, Vec b, double x, double y) {
    return (x-a.x)*(b.y-a.y)-(y-a.y)*(b.x-a.x);
}
void triangle(Pixel* image, Vertex a, Vertex b, Vertex c) {
    Vec p=a.pos, q=b.pos, r=c.pos;
    double area=edge(p,q,r.x,r.y);
    if (area <= 1e-8) return;
    int x0=std::max(0,int(std::min({p.x,q.x,r.x})));
    int x1=std::min(side-1,int(std::max({p.x,q.x,r.x})));
    int y0=std::max(0,int(std::min({p.y,q.y,r.y})));
    int y1=std::min(side-1,int(std::max({p.y,q.y,r.y})));
    for(int y=y0;y<=y1;++y) for(int x=x0;x<=x1;++x) {
        double f=edge(q,r,x+.5,y+.5)/area, g=edge(r,p,x+.5,y+.5)/area, h=1-f-g;
        if(std::min({f,g,h}) < -1e-7) continue;
        double z=p.z*f+q.z*g+r.z*h;
        Pixel& pixel=image[y*side+x];
        if(z>pixel.depth) pixel={a.color*f+b.color*g+c.color*h,z};
    }
}
void frame(double time) {
    std::vector<Pixel> image(side*side);
    std::vector<Vertex> vertices((around+1)*(across+1));
    for(int i=0;i<=around;++i) for(int j=0;j<=across;++j) {
        double u=i*tau/around, v=j*tau/across, step=.0001;
        Vec p=ring(u,v,time);
        Vec du=ring(u+step,v,time)-ring(u-step,v,time);
        Vec dv=ring(u,v+step,time)-ring(u,v-step,time);
        Vec normal=du.cross(dv).unit();
        double scale=side*.289/(1-.035*p.z);
        Vec screen={side*.5+scale*p.x,side*.5-scale*p.y,p.z};
        vertices[i*(across+1)+j]={screen,studio(p,normal)};
    }
    for(int i=0;i<around;++i) for(int j=0;j<across;++j) {
        auto* a=&vertices[i*(across+1)+j]; auto* b=a+across+1;
        triangle(image.data(),*a,*b,b[1]);
        triangle(image.data(),*a,b[1],a[1]);
    }
    for(int y=0;y<side;y+=samples) for(int x=0;x<side;x+=samples) {
        Vec c{}; int hits=0;
        for(int dy=0;dy<samples;++dy) for(int dx=0;dx<samples;++dx) {
            const auto& p=image[(y+dy)*side+x+dx];
            if(p.depth>-10) {c=c+p.color; ++hits;}
        }
        for(double v : {c.x,c.y,c.z}) std::putchar(hits?std::clamp(int(.5+v/hits),0,255):0);
        std::putchar(255*hits/(samples*samples));
    }
}
int main() {
    for(int i=0;i<64;++i) frame(i*tau/64);
    return std::ferror(stdout);
}
