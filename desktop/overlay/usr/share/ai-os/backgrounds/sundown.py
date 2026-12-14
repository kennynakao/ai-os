"""Offline render of an oblique torus in a colored studio. Requires NumPy and Pillow."""
from pathlib import Path
import sys
import numpy as np
from PIL import Image

w = int(sys.argv[1]) if len(sys.argv)>1 else 2560
h = 5*w//8
X = (np.arange(w,dtype='f')[None,:]/w-.545)*1.6
Y = .495-np.arange(h,dtype='f')[:,None]/h
c,s=np.cos(.49).astype('f'),np.sin(.49).astype('f')
u,v=X*c+Y*s,Y*c-X*s
a,b=np.cos(.95).astype('f'),np.sin(.95).astype('f')
R,r=.507,.217
z = np.full_like(u,.72)

for i in range(26):
    t=v*a-z*b
    j=v*b+z*a
    radial=np.sqrt(u*u+t*t)
    d=np.sqrt((radial-R)**2+j*j)-r
    z=np.maximum(-1,z-d)
# Refine the glancing rays to keep the inner contour smooth.
refine=(d>.000001) & (z>-.8)
U,V,Z=u[refine],v[refine],z[refine]
for i in range(124):
    T=V*a-Z*b
    J=V*b+Z*a
    Z=np.maximum(-1,Z-(np.sqrt((np.sqrt(U*U+T*T)-R)**2+J*J)-r))
z[refine]=Z
t=v*a-z*b
j=v*b+z*a
radial=np.sqrt(u*u+t*t)
inside = np.sqrt((radial-R)**2+j*j)-r < .000054
nx=u/(radial+.00001)*(radial-R)/r
ny=t/(radial+.00001)*(radial-R)/r
nz=j/r
x=nx*c-(ny*a+nz*b)*s
y=nx*s+(ny*a+nz*b)*c
z=nz*a-ny*b
rx,ry,rz=2*x*z,2*y*z,2*z*z-1
def sq(v): return v*v
def color(hexcode):
    return np.array(list(bytes.fromhex(hexcode)),dtype='f')
def glow(amount,hexcode):
    return amount[...,None]*color(hexcode)
def bump(value,width):
    return np.exp(-sq(value/width))
env=glow(bump((X+.14)*.9-.34*Y,.63),'10072f')+color('030312')
env+=glow(bump(X+.54,.63)*bump(Y-.25,.46),'1f0e37')
env+=glow(bump(X-.42,.56)*bump(Y+.28,.31),'31132e')
key=np.clip(.35-.4*x+.53*y+.12*z,0,1)
img=glow(key,'321692')+color('050320')
img+=glow(bump(ry-.32*rx-.1,.43)*(.7+.28*rz),'361e7c')
img+=glow(bump(ry-.55*rx-.12,.17)*np.clip(rz+.4,0,1),'38158e')
img+=glow(bump(ry-.33*rx-.27,.065)*np.clip(rz,0,1),'792b55')
img+=glow(bump(ry+.48-.22*rx,.285)*np.clip(.24-rz,0,1),'bd2458')
img+=glow(bump(ry+.42-.4*rx,.11)*np.clip(.35-rz+rx*.6,0,1),'d45124')
img+=glow(bump(ry-.66+.26*rx,.32)*np.clip(.56-rx,0,1),'c4372b')
img+=glow(bump(ry-.69+.26*rx,.072)*np.clip(.33-rx,0,1),'efa155')
img+=glow(bump(ry+.75-.33*rx,.19)*np.clip(rx+.37,0,1),'bd2947')
img+=glow(bump(ry+.75-.33*rx,.055)*np.clip(rx+.24,0,1),'f87b32')
img+=glow(np.exp(-24*np.abs(z)),'ab6aa0')
img*=np.clip(.9+(radial-R)*1.7,.43,1)[...,None]
img*=np.clip(1.1+Y*.7-X*.15,.6,1)[...,None]
out=np.where(inside[...,None],img,env)
out+=np.random.default_rng(13).normal(0,1.4,(h,w,1))
Image.fromarray(np.clip(out,0,255).astype('uint8')).save(sys.argv[2] if len(sys.argv)>2 else Path(__file__).with_suffix('.jpg'),quality=96,subsampling=0,optimize=True)
