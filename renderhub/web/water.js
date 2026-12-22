'use strict';
// The water in front of the wall. It mirrors the current picture and ripples where the pointer moves or clicks.
// It is only worked out while there are waves: after a few seconds without touching it, nothing runs, so the graphics card is free to render.
// Without WebGL 2 the page keeps its plain mirrored picture, see .mirror in style.css.
const Water = (() => {
  const canvas = document.getElementById('water'), world = document.getElementById('world'), still = world.querySelector('.still'), stones = world.querySelector('.steps');
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  // The camera the place was rendered with: metres across the wall, height of the eye, distance to the wall, height of the horizon in the picture
  const SPAN = 16, EYE = 1.12, AWAY = 12, HORIZON = .475, TALL = SPAN * 9 / 16, SHORE = HORIZON + EYE / TALL, DEEP = 9.2;
  const NX = 300, NZ = 172, ROW = NX + 2, CELL = SPAN / NX;
  let now = new Float32Array(ROW * (NZ + 2)), before = new Float32Array(now.length), slopes = new Float32Array(NX * NZ * 2);
  let gl = null, at = {}, tex = {}, running = false, last = 0, owed = 0, empty = false, picture = null, loaded = {};

  const VERTEX = `#version 300 es
in vec2 p; void main() { gl_Position = vec4(p, 0., 1.); }`;
  const FRAGMENT = `#version 300 es
precision highp float;
uniform sampler2D base, pic, wave;
uniform vec4 place, rect;                 // where the picture of the place and the render are, in pixels
uniform vec2 size; uniform float dpr, has, steps, sharp;
out vec4 colour;
float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p) { vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f); return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + 1.), f.x), f.y); }
vec2 slope(vec2 uv) {                     // smooth between the points of the wave grid
  vec2 n = vec2(${NX}., ${NZ}.), x = uv * n - .5, f = fract(x); x -= f;
  vec2 a = (1. - f) * (1. - f) * (1. - f) / 6., b = (4. + 3. * f * f * f - 6. * f * f) / 6., d = f * f * f / 6., c = 1. - a - b - d;
  vec2 g = a + b, h = c + d, u = (x - .5 + b / g) / n, v = (x + 1.5 + d / h) / n;
  return g.y * (g.x * texture(wave, u).xy + h.x * texture(wave, vec2(v.x, u.y)).xy) + h.y * (g.x * texture(wave, vec2(u.x, v.y)).xy + h.x * texture(wave, v).xy);
}
bool stone(vec2 uv) {
  vec3 d = vec3((uv.x - .5) * ${SPAN}., (${HORIZON} - uv.y) * ${TALL}., -${AWAY}.);
  for (int i = 0; i < 7; i++) {
    float z = 7.9 - float(i) * 1.16;
    vec3 a = (vec3(1.93, -.5, z - .47) - vec3(0, ${EYE}, ${AWAY})) / d, b = (vec3(3.19, .06, z + .47) - vec3(0, ${EYE}, ${AWAY})) / d, lo = min(a, b), hi = max(a, b);
    float t = max(lo.x, max(lo.y, lo.z)), water = ${EYE} / -d.y;
    if (t < min(hi.x, min(hi.y, hi.z)) && t < water) return true;
  }
  return false;
}
void main() {
  vec2 px = vec2(gl_FragCoord.x, size.y * dpr - gl_FragCoord.y) / dpr, uv = (px - place.xy) / place.zw;
  if (uv.y < ${SHORE.toFixed(5)}) { colour = vec4(0); return; }
  if (steps > .5 && stone(uv)) { colour = vec4(0); return; }
  float t = ${EYE} / ((uv.y - ${HORIZON}) * ${TALL}.);
  vec2 p = vec2((uv.x - .5) * ${SPAN}. * t, ${AWAY}. - ${AWAY}. * t), s = slope(vec2(p.x / ${SPAN}. + .5, p.y / ${DEEP})), d = s * vec2(.9, 1.5);
  vec2 q = uv + d;
  q.y = max(q.y, ${(SHORE + .002).toFixed(5)});
  if (steps > .5 && stone(q)) q = uv;
  vec3 c = textureGrad(base, q, vec2(1. / (dpr * place.z), 0), vec2(0, 1. / (dpr * place.w))).rgb;   // the edges of the stones would mislead texture()
  if (has > .5) {
    float down = (px.y - rect.w) / (size.y * .36);
    vec2 swell = vec2(noise(px * vec2(.011, .10)) + .5 * noise(px * vec2(.024, .21) + 9.), noise(px * vec2(.010, .09) + 31.) + .5 * noise(px * vec2(.022, .19) + 57.)) - .75;
    vec2 m = px + d * place.zw + swell * mix(6., 26., smoothstep(0., .35, down)) * step(0., down);
    vec2 r = vec2((m.x - rect.x) / (rect.y - rect.x), 1. - (m.y - rect.w) / (rect.w - rect.z));
    float inside = smoothstep(-.004, .004, r.x) * smoothstep(1.004, .996, r.x) * step(0., down) * smoothstep(0., .02, r.y);
    float strength = .64 * inside * mix(mix(1., .38, smoothstep(0., .45, down)), 0., smoothstep(.45, .94, down));
    c = mix(c, textureLod(pic, vec2(r.x, min(r.y, .999)), sharp + .7 + 2.2 * clamp(down, 0., 1.)).rgb, strength);
  }
  float shine = dot(s, vec2(.55, -.83));
  c += vec3(1., .94, .88) * clamp(shine * 3., -.12, .30);
  colour = vec4(c, 1.) * smoothstep(${SHORE.toFixed(5)}, ${(SHORE + .0025).toFixed(5)}, uv.y);
}`;

  function texture(unit, image, mip) {
    const t = gl.createTexture();
    gl.activeTexture(gl.TEXTURE0 + unit); gl.bindTexture(gl.TEXTURE_2D, t);
    for (const [k, v] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_MAG_FILTER, gl.LINEAR], [gl.TEXTURE_MIN_FILTER, mip ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
    if (image) { gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, gl.RGB, gl.UNSIGNED_BYTE, image); if (mip) gl.generateMipmap(gl.TEXTURE_2D); }
    return t;
  }
  function start() {
    gl = canvas.getContext('webgl2', {antialias: false, premultipliedAlpha: true, powerPreference: 'low-power', preserveDrawingBuffer: true});
    if (!gl || gl.isContextLost()) { gl = null; return; }
    const program = gl.createProgram();
    for (const [type, code] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, code); gl.compileShader(shader); gl.attachShader(program, shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) { console.warn('Water: ' + gl.getShaderInfoLog(shader)); gl = null; return; }
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) { gl = null; return; }
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0); gl.bindAttribLocation(program, 0, 'p');
    gl.vertexAttribPointer(gl.getAttribLocation(program, 'p'), 2, gl.FLOAT, false, 0, 0);
    at = {};
    for (const n of ['base', 'pic', 'wave', 'place', 'rect', 'size', 'dpr', 'has', 'steps', 'sharp']) at[n] = gl.getUniformLocation(program, n);
    gl.uniform1i(at.base, 0); gl.uniform1i(at.pic, 1); gl.uniform1i(at.wave, 2);
    tex = {wave: texture(2)};
    loaded = {};
    ground();
    if (picture) mirror(picture);
    draw();
  }
  function ground() {                                                        // the picture of the place that is on show
    if (!gl) return;
    const image = empty ? stones : still, key = empty ? 'stones' : 'still';
    if (!image.complete || !image.naturalWidth) { image.addEventListener('load', () => { ground(); draw(); }, {once: true}); return; }
    if (!loaded[key]) loaded[key] = texture(0, image, true);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, loaded[key]);
    document.body.classList.add('living');
  }
  function mirror(image) {
    picture = image;
    if (!gl) return;
    if (tex.pic) gl.deleteTexture(tex.pic);
    tex.pic = image ? texture(1, image, true) : null;
    draw();
  }
  function place() {
    const w = canvas.clientWidth, h = canvas.clientHeight, k = Math.max(w / 2560, h / 1440), pos = getComputedStyle(still).objectPosition.split(' ').map(x => parseFloat(x) / 100);
    return {w, h, x: (w - 2560 * k) * pos[0], y: (h - 1440 * k) * pos[1], pw: 2560 * k, ph: 1440 * k};
  }
  function draw() {
    if (!gl || gl.isContextLost()) return;
    const v = place(), dpr = Math.min(devicePixelRatio || 1, 1.5);
    if (!v.w) return;
    const cw = Math.round(v.w * dpr), ch = Math.round(v.h * dpr);
    if (canvas.width !== cw || canvas.height !== ch) { canvas.width = cw; canvas.height = ch; }
    gl.viewport(0, 0, cw, ch);
    for (let z = 0, o = 0; z < NZ; z++) for (let x = 0; x < NX; x++, o += 2) {
      const i = (z + 1) * ROW + x + 1;
      slopes[o] = (now[i + 1] - now[i - 1]) / (2 * CELL); slopes[o + 1] = (now[i + ROW] - now[i - ROW]) / (2 * CELL);
    }
    gl.activeTexture(gl.TEXTURE2); gl.bindTexture(gl.TEXTURE_2D, tex.wave);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RG16F, NX, NZ, 0, gl.RG, gl.FLOAT, slopes);
    const well = document.getElementById('well').getBoundingClientRect(), box = canvas.getBoundingClientRect(), has = tex.pic && well.width > 0;
    gl.uniform4f(at.place, v.x, v.y, v.pw, v.ph);
    gl.uniform4f(at.rect, well.left - box.left, well.right - box.left, well.top - box.top, well.bottom - box.top);
    gl.uniform2f(at.size, v.w, v.h);
    gl.uniform1f(at.dpr, dpr); gl.uniform1f(at.has, has ? 1 : 0); gl.uniform1f(at.steps, empty ? 1 : 0);
    gl.uniform1f(at.sharp, has ? Math.max(0, Math.log2(picture.naturalWidth / (well.width * dpr))) : 0);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
  function advance(times) {                                                  // waves run outwards, bounce off the wall and fade; says whether any are left
    let most = 0;
    for (; times > 0; times--) {
      most = 0;
      for (let x = 0; x < ROW; x++) now[x] = now[x + ROW];                    // the wall sends them back
      for (let z = 1; z <= NZ; z++) for (let x = 1; x <= NX; x++) {
        const i = z * ROW + x, edge = Math.min(x, NX + 1 - x, NZ + 1 - z), fade = edge < 14 ? .89 + .0068 * edge : .985;
        const h = (2 * now[i] - before[i] + .22 * (now[i - 1] + now[i + 1] + now[i - ROW] + now[i + ROW] - 4 * now[i]));
        before[i] = h * fade;
        now[i] *= .9985;
        if (h > most) most = h;
      }
      [now, before] = [before, now];
    }
    return most > 1.1e-4;
  }
  function loop(t) {
    owed = Math.min(owed + (t - last) / 16.7, 3); last = t;
    const n = Math.floor(owed); owed -= n;
    if (n) { running = advance(n); draw(); }
    if (running) requestAnimationFrame(loop); else { now.fill(0); before.fill(0); draw(); }
  }
  function spot(x, y) {                                                      // a point of the window to metres on the water, or nothing when it is on the wall
    const v = place(), box = canvas.getBoundingClientRect(), u = (x - box.left - v.x) / v.pw, w = (y - box.top - v.y) / v.ph;
    if (w < SHORE + .004) return null;
    const t = EYE / ((w - HORIZON) * TALL);
    return [(u - .5) * SPAN * t, AWAY - AWAY * t];
  }
  function push(p, power, wide) {
    const cx = (p[0] / SPAN + .5) * NX + 1, cz = p[1] / DEEP * NZ + 1, r = Math.ceil(wide * 3);
    for (let z = Math.max(1, Math.floor(cz - r)); z <= Math.min(NZ, cz + r); z++) for (let x = Math.max(1, Math.floor(cx - r)); x <= Math.min(NX, cx + r); x++) {
      const k = ((x - cx) ** 2 + (z - cz) ** 2) / (wide * wide);
      now[z * ROW + x] -= power * (1 - k) * Math.exp(-k);
    }
  }
  function drop(x, y, power = .013, wide = 3.6) {
    if (!gl || calm.matches) return;
    const p = spot(x, y);
    if (!p) return;
    push(p, power, wide);
    if (!running) { running = true; last = performance.now(); owed = 1; requestAnimationFrame(loop); }
  }
  let trail = null;
  function stroke(x, y) {                                                    // the pointer drawn through the water
    const p = gl && !calm.matches && spot(x, y);
    if (!p) { trail = null; return; }
    if (trail) {
      const far = Math.hypot(p[0] - trail[0], p[1] - trail[1]), n = Math.min(12, Math.ceil(far / .12));
      for (let i = 1; i <= n && far > .02; i++) push([trail[0] + (p[0] - trail[0]) * i / n, trail[1] + (p[1] - trail[1]) * i / n], Math.min(.0030, .0022 * far / n / .12 + .0008), 2.6);
      if (far > .02 && !running) { running = true; last = performance.now(); owed = 1; requestAnimationFrame(loop); }
    }
    trail = p;
  }

  canvas.addEventListener('webglcontextlost', () => { gl = null; running = false; document.body.classList.remove('living'); });   // happens when the graphics driver restarts
  canvas.addEventListener('webglcontextrestored', start);
  const sizes = new ResizeObserver(() => draw());                            // also when the picture appears or gets another shape
  sizes.observe(canvas); sizes.observe(document.getElementById('well'));
  start();
  return {mirror, drop, stroke, draw, advance, quiet: () => !running, empty(on) { if (on === empty) return; empty = on; ground(); draw(); }};
})();
