/**
 * Planet surfaces for the orrery.
 *
 * Three shaders rather than fourteen: a rocky body, a banded gas body, and the
 * networked globe. Which one an agent gets says something about the agent — the Device
 * agent, whose whole job is machines talking to each other, gets the network.
 *
 * Every planet is lit from the star at the origin, so the terminator always points the
 * right way and the scene reads as a real system rather than as floating balls.
 */

export const planetVertexShader = /* glsl */ `
  varying vec3 vNormalW;
  varying vec3 vPositionL;
  varying vec3 vWorld;

  void main() {
    vNormalW = normalize(mat3(modelMatrix) * normal);
    vPositionL = normalize(position);
    vec4 world = modelMatrix * vec4(position, 1.0);
    vWorld = world.xyz;
    gl_Position = projectionMatrix * viewMatrix * world;
  }
`;

/** Shared noise + lighting preamble. */
const COMMON = /* glsl */ `
  uniform float uTime;
  uniform float uActivity;   // 0..1  how busy this agent is
  uniform vec3  uBase;
  uniform vec3  uAccent;
  uniform vec3  uGlow;

  varying vec3 vNormalW;
  varying vec3 vPositionL;
  varying vec3 vWorld;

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
    vec4 norm = taylorInvSqrt(vec4(dot(p0,p0), dot(p1,p1), dot(p2,p2), dot(p3,p3)));
    p0 *= norm.x; p1 *= norm.y; p2 *= norm.z; p3 *= norm.w;
    vec4 m = max(0.6 - vec4(dot(x0,x0), dot(x1,x1), dot(x2,x2), dot(x3,x3)), 0.0);
    m = m * m;
    return 42.0 * dot(m * m, vec4(dot(p0,x0), dot(p1,x1), dot(p2,x2), dot(p3,x3)));
  }

  float fbm(vec3 p) {
    float sum = 0.0, amp = 0.5, freq = 1.0;
    for (int i = 0; i < 4; i++) { sum += amp * snoise(p * freq); freq *= 2.1; amp *= 0.5; }
    return sum;
  }

  // The star sits at the origin, so the light direction falls out of world position.
  float sunlight() {
    vec3 toStar = normalize(-vWorld);
    return clamp(dot(normalize(vNormalW), toStar), 0.0, 1.0);
  }

  float rim() {
    vec3 toStar = normalize(-vWorld);
    return pow(1.0 - clamp(dot(normalize(vNormalW), toStar), 0.0, 1.0), 3.0);
  }
`;

export const rockyFragmentShader = /* glsl */ `
  precision highp float;
  ${COMMON}

  void main() {
    float relief = fbm(vPositionL * 3.4) * 0.5 + 0.5;
    float craters = smoothstep(0.62, 0.78, fbm(vPositionL * 8.0) * 0.5 + 0.5);

    vec3 col = mix(uBase * 0.55, uBase, relief);
    col = mix(col, uAccent, craters * 0.45);

    float lit = sunlight();
    // A night side that is dark but not black — the corona lights it faintly.
    col *= 0.10 + 0.95 * lit;
    col += uGlow * rim() * (0.22 + 0.6 * uActivity);

    gl_FragColor = vec4(col, 1.0);
  }
`;

export const gasFragmentShader = /* glsl */ `
  precision highp float;
  ${COMMON}

  void main() {
    // Latitude bands, warped so they churn rather than sitting as clean stripes.
    float warp = fbm(vPositionL * 2.2 + vec3(0.0, 0.0, uTime * 0.04)) * 0.35;
    float bands = sin((vPositionL.y + warp) * 16.0) * 0.5 + 0.5;
    float storm = smoothstep(0.72, 0.92, fbm(vPositionL * 4.5 + uTime * 0.02) * 0.5 + 0.5);

    vec3 col = mix(uBase, uAccent, bands);
    col = mix(col, uGlow, storm * 0.5);

    float lit = sunlight();
    col *= 0.10 + 0.95 * lit;
    col += uGlow * rim() * (0.26 + 0.6 * uActivity);

    gl_FragColor = vec4(col, 1.0);
  }
`;

/**
 * The networked globe.
 *
 * A dark continental mass under a glowing meridian grid, with data points that light
 * up and fade across the surface. It is the Device agent's planet, and the density of
 * lit points tracks how much that agent is doing — so the globe is a readout, not a
 * wallpaper.
 */
export const networkFragmentShader = /* glsl */ `
  precision highp float;
  ${COMMON}

  float hash21(vec2 p) {
    return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
  }

  void main() {
    // Landmasses: a thresholded noise field, so there is something under the grid.
    float land = smoothstep(0.48, 0.56, fbm(vPositionL * 2.6) * 0.5 + 0.5);

    // Spherical coordinates give a real lat/long graticule rather than a UV grid that
    // pinches at the poles.
    float lat = asin(clamp(vPositionL.y, -1.0, 1.0));
    float lon = atan(vPositionL.z, vPositionL.x);

    float latLines = smoothstep(0.94, 1.0, abs(sin(lat * 24.0)));
    float lonLines = smoothstep(0.94, 1.0, abs(sin(lon * 18.0)));
    float grid = max(latLines, lonLines * cos(lat));  // meridians converge at the poles

    // Data points on the graticule's cells, blinking on their own phase.
    vec2 cell = vec2(floor(lon * 9.0), floor(lat * 12.0));
    float seed = hash21(cell);
    float phase = fract(uTime * (0.18 + seed * 0.4) + seed);
    float node = smoothstep(0.55, 1.0, seed) * smoothstep(0.0, 0.15, phase) *
                 smoothstep(0.55, 0.2, phase);

    float cellCentre = 1.0 - smoothstep(0.0, 0.22, length(fract(vec2(lon * 9.0, lat * 12.0)) - 0.5));

    vec3 col = mix(uBase * 0.22, uBase * 0.8, land);
    col += uAccent * grid * 0.55;
    col += uGlow * node * cellCentre * (2.2 + 3.0 * uActivity);

    float lit = sunlight();
    // The grid stays visible on the night side — that is the point of a network map.
    col *= 0.34 + 0.7 * lit;
    col += uAccent * grid * 0.25;
    col += uGlow * rim() * (0.35 + 0.7 * uActivity);

    gl_FragColor = vec4(col, 1.0);
  }
`;

export const atmosphereVertexShader = planetVertexShader;

export const atmosphereFragmentShader = /* glsl */ `
  precision highp float;

  uniform vec3  uGlow;
  uniform float uActivity;

  varying vec3 vNormalW;
  varying vec3 vPositionL;
  varying vec3 vWorld;

  void main() {
    vec3 toCamera = normalize(cameraPosition - vWorld);
    float mu = clamp(dot(normalize(-vNormalW), toCamera), 0.0, 1.0);
    float glow = pow(1.0 - mu, 4.0) * smoothstep(0.0, 0.3, mu);
    gl_FragColor = vec4(uGlow * glow * (1.0 + uActivity), glow * (0.5 + 0.5 * uActivity));
  }
`;
