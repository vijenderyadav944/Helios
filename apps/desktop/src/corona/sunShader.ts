/**
 * The Corona — the sun's surface, as a shader.
 *
 * Modelled on H-alpha solar photography rather than a generic fireball. The
 * distinctive thing in those images is not blobby noise: it is **fibrils** — hair-like
 * filaments of plasma following magnetic field lines, swirling into vortices and
 * radiating out of sunspots as penumbral fans, under a white-hot limb.
 *
 * That texture comes from smearing noise along a flow direction (a cheap line integral
 * convolution). Isotropic FBM gives clouds; FBM sampled along a field gives hair. The
 * flow field is a curl of low-frequency noise, bent radial near each sunspot, which is
 * what produces the fan structure around spots in the real photographs.
 *
 * Everything is still bound to a real reading:
 *
 *   fibril churn        <- CPU load        the surface boils faster under load
 *   surface temperature <- health score    a struggling machine is a cooler, dimmer star
 *   sunspots            <- open alerts     one per unresolved problem, in its agent's sector
 *   voice glow          <- speaking        the star brightens and steadies when it talks
 */

export const MAX_SPOTS = 12;

export const sunVertexShader = /* glsl */ `
  varying vec3 vNormalW;
  varying vec3 vPositionL;
  varying vec3 vViewDir;

  void main() {
    vNormalW = normalize(mat3(modelMatrix) * normal);
    vPositionL = normalize(position);
    vec4 world = modelMatrix * vec4(position, 1.0);
    vViewDir = normalize(cameraPosition - world.xyz);
    gl_Position = projectionMatrix * viewMatrix * world;
  }
`;

export const sunFragmentShader = /* glsl */ `
  precision highp float;

  uniform float uTime;
  uniform float uChurn;      // 0..1  CPU load
  uniform float uHealth;     // 0..1  health score
  uniform float uPulse;      // 0..1  transient flash when an action completes
  uniform float uVoice;      // 0..1  speaking or listening
  uniform int   uSpotCount;
  uniform vec4  uSpots[${MAX_SPOTS}];   // xyz = direction on the sphere, w = angular radius

  uniform vec3 uUmbra;
  uniform vec3 uChromosphere;
  uniform vec3 uPhotosphere;
  uniform vec3 uCorona;
  uniform vec3 uPlasma;

  varying vec3 vNormalW;
  varying vec3 vPositionL;
  varying vec3 vViewDir;

  // --- Simplex noise 3D (Ashima Arts / Stefan Gustavson, MIT) -------------
  vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
  vec4 mod289(vec4 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
  vec4 permute(vec4 x) { return mod289(((x * 34.0) + 1.0) * x); }
  vec4 taylorInvSqrt(vec4 r) { return 1.79284291400159 - 0.85373472095314 * r; }

  float snoise(vec3 v) {
    const vec2 C = vec2(1.0 / 6.0, 1.0 / 3.0);
    const vec4 D = vec4(0.0, 0.5, 1.0, 2.0);

    vec3 i  = floor(v + dot(v, C.yyy));
    vec3 x0 = v - i + dot(i, C.xxx);

    vec3 g = step(x0.yzx, x0.xyz);
    vec3 l = 1.0 - g;
    vec3 i1 = min(g.xyz, l.zxy);
    vec3 i2 = max(g.xyz, l.zxy);

    vec3 x1 = x0 - i1 + C.xxx;
    vec3 x2 = x0 - i2 + C.yyy;
    vec3 x3 = x0 - D.yyy;

    i = mod289(i);
    vec4 p = permute(permute(permute(
              i.z + vec4(0.0, i1.z, i2.z, 1.0))
            + i.y + vec4(0.0, i1.y, i2.y, 1.0))
            + i.x + vec4(0.0, i1.x, i2.x, 1.0));

    float n_ = 0.142857142857;
    vec3 ns = n_ * D.wyz - D.xzx;
    vec4 j = p - 49.0 * floor(p * ns.z * ns.z);

    vec4 x_ = floor(j * ns.z);
    vec4 y_ = floor(j - 7.0 * x_);

    vec4 x = x_ * ns.x + ns.yyyy;
    vec4 y = y_ * ns.x + ns.yyyy;
    vec4 h = 1.0 - abs(x) - abs(y);

    vec4 b0 = vec4(x.xy, y.xy);
    vec4 b1 = vec4(x.zw, y.zw);

    vec4 s0 = floor(b0) * 2.0 + 1.0;
    vec4 s1 = floor(b1) * 2.0 + 1.0;
    vec4 sh = -step(h, vec4(0.0));

    vec4 a0 = b0.xzyw + s0.xzyw * sh.xxyy;
    vec4 a1 = b1.xzyw + s1.xzyw * sh.zzww;

    vec3 p0 = vec3(a0.xy, h.x);
    vec3 p1 = vec3(a0.zw, h.y);
    vec3 p2 = vec3(a1.xy, h.z);
    vec3 p3 = vec3(a1.zw, h.w);

    vec4 norm = taylorInvSqrt(vec4(dot(p0, p0), dot(p1, p1), dot(p2, p2), dot(p3, p3)));
    p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;

    vec4 m = max(0.6 - vec4(dot(x0, x0), dot(x1, x1), dot(x2, x2), dot(x3, x3)), 0.0);
    m = m * m;
    return 42.0 * dot(m * m, vec4(dot(p0, x0), dot(p1, x1), dot(p2, x2), dot(p3, x3)));
  }

  float fbm3(vec3 p, float t) {
    float sum = 0.0, amp = 0.5, freq = 1.0;
    for (int i = 0; i < 3; i++) {
      sum += amp * snoise(p * freq + vec3(0.0, 0.0, t));
      freq *= 2.13;
      amp *= 0.5;
    }
    return sum;
  }

  // Build a tangent frame so the flow field lives on the sphere's surface.
  void tangentFrame(vec3 n, out vec3 t, out vec3 b) {
    vec3 up = abs(n.y) < 0.92 ? vec3(0.0, 1.0, 0.0) : vec3(1.0, 0.0, 0.0);
    t = normalize(cross(up, n));
    b = cross(n, t);
  }

  void main() {
    vec3 n = normalize(vPositionL);
    float t = uTime * (0.04 + uChurn * 0.30);

    vec3 tang, bitan;
    tangentFrame(n, tang, bitan);

    // --- flow field -------------------------------------------------------
    // A slowly turning angle field. Filaments follow it, which is what makes the
    // surface read as magnetised plasma rather than as smoke.
    float angle = fbm3(n * 2.1, t * 0.35) * 3.14159 * 2.0;
    vec3 flow = normalize(cos(angle) * tang + sin(angle) * bitan);

    // Near a sunspot the field goes radial, producing the penumbral fan that makes
    // spots in real photographs look like they are combing the surface around them.
    float spot = 0.0;
    float spotEdge = 0.0;
    for (int i = 0; i < ${MAX_SPOTS}; i++) {
      if (i >= uSpotCount) break;
      vec4 s = uSpots[i];
      vec3 dir = normalize(s.xyz);
      float d = acos(clamp(dot(n, dir), -1.0, 1.0));

      float umbra = 1.0 - smoothstep(s.w * 0.34, s.w * 0.52, d);
      float penumbra = 1.0 - smoothstep(s.w * 0.52, s.w, d);
      spot = max(spot, umbra);
      spotEdge = max(spotEdge, penumbra - umbra);

      // Blend the flow toward "away from this spot" across the penumbra.
      vec3 away = normalize(n - dir * dot(n, dir) + 1e-5);
      flow = normalize(mix(flow, away, penumbra * 0.85));
    }

    // --- fibrils ----------------------------------------------------------
    // Smear noise along the flow. Seven taps is enough to read as hair without
    // costing a frame; the triangular weighting keeps the strands soft-ended.
    // Higher frequency across the strand, longer smear along it: that ratio is what
    // decides whether the surface reads as hair or as smoke.
    vec3 p = n * 14.0;
    float fib = 0.0, weight = 0.0;
    for (int i = -3; i <= 3; i++) {
      float f = float(i);
      float w = 1.0 - abs(f) / 4.0;
      fib += snoise(p + flow * f * 0.52 + vec3(0.0, 0.0, t * 1.6)) * w;
      weight += w;
    }
    fib = fib / weight;

    // Finer strands on top, smeared harder, for the woven look up close.
    float fine = 0.0; weight = 0.0;
    for (int i = -2; i <= 2; i++) {
      float f = float(i);
      float w = 1.0 - abs(f) / 3.0;
      fine += snoise(n * 36.0 + flow * f * 0.62 + vec3(0.0, 0.0, t * 2.4)) * w;
      weight += w;
    }
    fine = fine / weight;

    float surface = clamp((fib * 0.68 + fine * 0.32) * 0.5 + 0.5, 0.0, 1.0);
    surface = clamp((surface - 0.5) * 1.85 + 0.5, 0.0, 1.0);  // contrast

    // Plage: bright active regions, sparse and slowly drifting.
    float plage = smoothstep(0.42, 0.86, fbm3(n * 3.4 + 17.0, t * 0.22) * 0.5 + 0.5);

    // --- geometry ---------------------------------------------------------
    float mu = clamp(dot(normalize(vNormalW), normalize(vViewDir)), 0.0, 1.0);

    // Limb *brightening*, not darkening. In H-alpha the edge blazes, and that ring of
    // white fire around a dark disc is the single most recognisable thing in the
    // reference photographs — so the disc has to stay dark for the edge to read.
    float limb = pow(1.0 - mu, 2.1);
    float core = 0.18 + 0.46 * mu;

    float vigour = mix(0.55, 1.0, uHealth);
    float speaking = uVoice;

    // --- colour -----------------------------------------------------------
    // Deep maroon in the quiet lanes, orange along the fibrils, white at the crests.
    // The lanes carry most of the disc, which is what leaves room for the crests and
    // the limb to actually look hot.
    vec3 col = mix(uUmbra * 1.5, uChromosphere * 0.42, smoothstep(0.0, 0.40, surface));
    col = mix(col, uChromosphere, smoothstep(0.36, 0.62, surface));
    col = mix(col, uPhotosphere, smoothstep(0.60, 0.85, surface));
    col = mix(col, uCorona, smoothstep(0.86, 1.0, surface) * (0.5 + 0.4 * uHealth));
    col += uPhotosphere * plage * 0.55 * smoothstep(0.45, 0.9, surface);

    col *= core * vigour;

    // Sunspots: a near-black umbra with a hot ring where the fan begins.
    col = mix(col, uUmbra * 0.35, spot * 0.97);
    col += uPhotosphere * spotEdge * 0.34;

    // The blazing limb, plus the chromospheric ring just inside it.
    col += mix(uPhotosphere, uCorona, 0.58) * limb * (1.45 + 0.55 * uHealth);
    col += uChromosphere * pow(1.0 - mu, 3.4) * 1.2;

    // Action flash, and the steadier, brighter state while Helios is speaking.
    col += uPhotosphere * uPulse * 0.42;
    col += mix(uPhotosphere, uPlasma, 0.30) * speaking * 0.34 * (0.35 + surface);

    gl_FragColor = vec4(col, 1.0);
  }
`;

/**
 * Corona halo: a larger backside sphere with an inverse-fresnel falloff. Additive, so
 * it reads as light rather than as a shell around the star. Widens while speaking.
 */
export const coronaVertexShader = /* glsl */ `
  varying vec3 vNormalW;
  varying vec3 vViewDir;
  varying vec3 vPositionL;

  void main() {
    vNormalW = normalize(mat3(modelMatrix) * normal);
    vPositionL = normalize(position);
    vec4 world = modelMatrix * vec4(position, 1.0);
    vViewDir = normalize(cameraPosition - world.xyz);
    gl_Position = projectionMatrix * viewMatrix * world;
  }
`;

export const coronaFragmentShader = /* glsl */ `
  precision highp float;

  uniform float uTime;
  uniform float uHealth;
  uniform float uVoice;
  uniform vec3  uPhotosphere;
  uniform vec3  uChromosphere;
  uniform vec3  uPlasma;

  varying vec3 vNormalW;
  varying vec3 vViewDir;
  varying vec3 vPositionL;

  float hash(vec3 p) {
    return fract(sin(dot(p, vec3(12.9898, 78.233, 37.719))) * 43758.5453);
  }

  void main() {
    // Rendered back-face first, so the visible surface has its normal pointing away.
    float mu = clamp(dot(normalize(-vNormalW), normalize(vViewDir)), 0.0, 1.0);

    // A tight rim: zero at this sphere's silhouette and zero before it reaches the
    // star, or the halo reads as a second disc drawn around the sun.
    float glow = pow(1.0 - mu, 5.5) * smoothstep(0.0, 0.26, mu);

    // Ragged streamers, so the corona has structure instead of being a clean ring.
    float streak = 0.72 + 0.28 * hash(floor(normalize(vPositionL) * 26.0));
    float breath = 0.94 + 0.06 * sin(uTime * 0.45);

    vec3 col = mix(uChromosphere, uPhotosphere, uHealth);
    col = mix(col, uPlasma, uVoice * 0.35);
    col *= glow * breath * streak * (1.0 + uVoice * 0.5);

    gl_FragColor = vec4(col, glow * streak * (0.34 + 0.42 * uHealth + 0.3 * uVoice));
  }
`;
