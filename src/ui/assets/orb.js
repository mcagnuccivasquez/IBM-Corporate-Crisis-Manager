/* Interactive orb: a WebGL sphere filled with a slow, fluid blue/lilac/sakura gradient.
   Moving the mouse over it swirls the colours and sends out ripples ("splash");
   clicking makes a stronger splash. Falls back to a CSS gradient without WebGL.
   Usage: <div class="acme-orb" id="..."><canvas></canvas></div>, then initOrb(el). */
(function () {
  const W = window;
  if (W.initOrb) { document.querySelectorAll(".acme-orb-host").forEach(W.initOrb); return; }

  const VERT = "attribute vec2 a;void main(){gl_Position=vec4(a,0.,1.);}";
  const FRAG = `
precision highp float;
uniform vec2 uRes; uniform float uTime; uniform vec2 uMouse; uniform float uHover;
uniform vec4 uRip[8];
float hash(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float noise(vec2 p){vec2 i=floor(p),f=fract(p);vec2 u=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1.,0.)),u.x),mix(hash(i+vec2(0.,1.)),hash(i+vec2(1.,1.)),u.x),u.y);}
float fbm(vec2 p){float v=0.,a=.5;for(int i=0;i<5;i++){v+=a*noise(p);p=p*2.03+vec2(1.7,9.2);a*=.5;}return v;}
void main(){
  vec2 p=(gl_FragCoord.xy*2.-uRes)/min(uRes.x,uRes.y);
  float R=.86; float r=length(p);
  vec2 q=p;
  for(int i=0;i<8;i++){vec4 k=uRip[i];float age=uTime-k.z;
    if(age<0.||age>2.6)continue;
    vec2 d=q-k.xy;float dist=length(d);
    float wave=sin(dist*26.-age*10.)*exp(-age*1.7)*exp(-dist*2.6)*k.w;
    q+=(d/(dist+1e-4))*wave*.07;}
  vec2 dm=q-uMouse;float md=length(dm);
  float sw=uHover*1.4*exp(-md*md*5.);
  float s=sin(sw),c=cos(sw);q=uMouse+mat2(c,-s,s,c)*dm;
  float t=uTime*.11;
  vec2 w=vec2(fbm(q*1.35+vec2(t,-t)),fbm(q*1.35+vec2(-t*.8,t*1.1)+3.1));
  float n=fbm(q*1.7+w*1.7+t);
  vec3 deep=vec3(.16,.33,.62),blue=vec3(.31,.53,.82),lilac=vec3(.65,.61,.92),pink=vec3(.95,.66,.78),cream=vec3(1.,.95,.94),sky=vec3(.70,.82,1.);
  vec3 col=mix(deep,blue,smoothstep(.15,.5,n));
  col=mix(col,lilac,smoothstep(.4,.75,w.y));
  col=mix(col,pink,smoothstep(.48,.82,w.x));
  col=mix(col,cream,smoothstep(.6,.98,n*w.y*1.7));
  col=mix(col,sky,smoothstep(.62,.95,w.y*n*1.5)*.45);
  float z=sqrt(max(0.,R*R-r*r))/R;
  vec3 nr=normalize(vec3(p/R,z));
  vec3 L=normalize(vec3(-.45,.6,.85));
  float diff=.72+.28*dot(nr,L);
  float spec=pow(max(0.,dot(reflect(-L,nr),vec3(0.,0.,1.))),28.)*.32;
  float rim=pow(1.-z,2.6)*.5;
  col=col*diff+spec+rim*vec3(.78,.86,1.);
  float mask=smoothstep(R,R-.01,r);
  float glow=exp(-max(r-R,0.)*9.)*.22*(1.-mask)*smoothstep(1.,.9,r);
  vec3 outc=col*mask+vec3(.55,.62,.98)*glow;
  gl_FragColor=vec4(outc,max(mask,glow));
}`;

  W.initOrb = function (host) {
    if (!host || host.dataset.orb) return;
    host.dataset.orb = "1";
    const canvas = host.querySelector("canvas");
    const reduce = W.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const gl = canvas.getContext("webgl", { premultipliedAlpha: true, antialias: true, alpha: true });
    if (!gl) { host.classList.add("no-gl"); return; }

    const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
    const prog = gl.createProgram();
    try { gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG)); }
    catch (e) { console.warn("orb shader:", e); host.classList.add("no-gl"); return; }
    gl.linkProgram(prog); gl.useProgram(prog);
    const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, "a"); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const U = (n) => gl.getUniformLocation(prog, n);
    const uRes = U("uRes"), uTime = U("uTime"), uMouse = U("uMouse"), uHover = U("uHover"), uRip = U("uRip");
    gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);

    const rips = new Float32Array(32).fill(-10); let ripI = 0;
    let mouse = [0, 0], target = [0, 0], hover = 0, hoverT = 0, lastRip = 0, last = null, t0 = performance.now();
    const now = () => (performance.now() - t0) / 1000;
    const addRip = (x, y, s) => { rips.set([x, y, now(), s], (ripI++ % 8) * 4); };

    const resize = () => {
      const dpr = Math.min(W.devicePixelRatio || 1, 2), r = canvas.getBoundingClientRect();
      canvas.width = Math.max(2, r.width * dpr); canvas.height = Math.max(2, r.height * dpr);
      gl.viewport(0, 0, canvas.width, canvas.height);
    };
    resize(); new ResizeObserver(resize).observe(canvas);

    // mouse in orb space: -1..1 on the short side, y up
    const toOrb = (e) => { const r = canvas.getBoundingClientRect(), m = Math.min(r.width, r.height);
      return [((e.clientX - r.left) * 2 - r.width) / m, -((e.clientY - r.top) * 2 - r.height) / m]; };
    W.addEventListener("mousemove", (e) => {
      const p = toOrb(e), inside = Math.hypot(p[0], p[1]) < 0.9;
      target = p; hoverT = inside ? 1 : 0;
      if (inside) {
        const t = now(), speed = last ? Math.hypot(p[0] - last[0], p[1] - last[1]) : 0;
        if (t - lastRip > 0.09 && speed > 0.01) { addRip(p[0], p[1], Math.min(1, 0.35 + speed * 6)); lastRip = t; }
      }
      last = p;
      // whole orb leans gently toward the mouse (vars on the section, so text effects can follow)
      const r = host.getBoundingClientRect(), cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      const scope = host.closest("section") || host;
      scope.style.setProperty("--ox", ((e.clientX - cx) / W.innerWidth * 18).toFixed(2) + "px");
      scope.style.setProperty("--oy", ((e.clientY - cy) / W.innerHeight * 18).toFixed(2) + "px");
    }, { passive: true });
    canvas.addEventListener("pointerdown", (e) => { const p = toOrb(e); addRip(p[0], p[1], 1.6); });

    let visible = true;
    new IntersectionObserver((es) => { visible = es[0].isIntersecting; }).observe(canvas);
    const frame = () => {
      if (!document.body.contains(canvas)) return;   // page changed: stop
      if (visible) {
        mouse[0] += (target[0] - mouse[0]) * 0.12; mouse[1] += (target[1] - mouse[1]) * 0.12;
        hover += (hoverT - hover) * 0.06;
        gl.uniform2f(uRes, canvas.width, canvas.height); gl.uniform1f(uTime, reduce ? 3.0 : now());
        gl.uniform2f(uMouse, mouse[0], mouse[1]); gl.uniform1f(uHover, hover); gl.uniform4fv(uRip, rips);
        gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.drawArrays(gl.TRIANGLES, 0, 3);
      }
      if (!reduce) requestAnimationFrame(frame);
    };
    frame();
  };
  document.querySelectorAll(".acme-orb-host").forEach(W.initOrb);
})();
