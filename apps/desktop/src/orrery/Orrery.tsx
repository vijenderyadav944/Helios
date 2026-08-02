/**
 * The Orrery — the agent roster as a solar system.
 *
 * Thirteen planets orbit the star, one per agent, ordered outward by sector so their
 * positions match the orbit rail exactly. When an agent starts working the camera
 * flies to its planet; when everything goes quiet it pulls back to the whole system.
 *
 * The navigation *is* the status display: where you are looking tells you what Helios
 * is doing. A planet's glow and orbital speed track its agent's activity, and a
 * degraded agent's world goes cold and red.
 */

import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { useMemo, useRef } from 'react';
import * as THREE from 'three';

import { MAX_SPOTS, sunFragmentShader, sunVertexShader } from '../corona/sunShader';
import type { AgentSnapshot } from '../lib/types';
import {
  atmosphereFragmentShader,
  atmosphereVertexShader,
  gasFragmentShader,
  networkFragmentShader,
  planetVertexShader,
  rockyFragmentShader,
} from './planetShader';

type Surface = 'rocky' | 'gas' | 'network';

interface Body {
  id: string;
  name: string;
  surface: Surface;
  radius: number;
  orbit: number;
  speed: number;
  phase: number;
  tilt: number;
  base: string;
  accent: string;
  glow: string;
  moons: number;
}

/**
 * Each agent's world is characterised by what the agent does — the Device agent, whose
 * job is machines talking to each other, gets the networked globe.
 */
const SURFACES: Record<string, Surface> = {
  device: 'network',
  memory: 'network',
  health: 'rocky',
  planner: 'rocky',
  voice: 'gas',
  vision: 'gas',
  file: 'rocky',
  coding: 'rocky',
  browser: 'gas',
  comms: 'gas',
  productivity: 'rocky',
  automation: 'rocky',
  security: 'rocky',
};

const PALETTE: Record<string, [string, string, string]> = {
  health: ['#8a4a20', '#d98b3a', '#ffb000'],
  planner: ['#4a3a7a', '#7b4bff', '#9d7bff'],
  memory: ['#1d3a4a', '#2f7f9f', '#5fd0ff'],
  voice: ['#7a3520', '#c96a2a', '#ffb000'],
  vision: ['#5a2f5a', '#a04ba0', '#e08fe0'],
  file: ['#5a4a2a', '#a08a4a', '#ffd98a'],
  coding: ['#2a4a3a', '#4a9a6a', '#7fe0a0'],
  browser: ['#3a3a6a', '#5f6fbf', '#9fb0ff'],
  comms: ['#6a3a4a', '#bf5f7f', '#ff9fbf'],
  productivity: ['#4a5a2a', '#8aa04a', '#d0e08a'],
  automation: ['#5a3a1a', '#a06a2a', '#ffc060'],
  device: ['#14303f', '#2f9fbf', '#5fe0ff'],
  security: ['#5a1f1a', '#bf3a2a', '#ff4d1c'],
};

function bodies(agents: AgentSnapshot[]): Body[] {
  const orbiting = agents.filter((a) => a.id !== 'orchestrator');
  return orbiting.map((agent, index) => {
    const [base, accent, glow] = PALETTE[agent.id] ?? ['#4a3a2a', '#8a6a4a', '#ffb000'];
    return {
      id: agent.id,
      name: agent.name,
      surface: SURFACES[agent.id] ?? 'rocky',
      // Slight size variation keyed to the id keeps it from looking like a diagram.
      radius: 0.19 + ((index * 0.37) % 1) * 0.14,
      orbit: 2.2 + index * 0.66,
      // Inner planets move faster, as they should.
      speed: 0.16 / Math.sqrt(1 + index * 0.4),
      phase: (index / orbiting.length) * Math.PI * 2,
      tilt: ((index * 0.23) % 1 - 0.5) * 0.28,
      base,
      accent,
      glow,
      moons: agent.id === 'device' ? 1 : index % 4 === 3 ? 1 : 0,
    };
  });
}

const FRAGMENTS: Record<Surface, string> = {
  rocky: rockyFragmentShader,
  gas: gasFragmentShader,
  network: networkFragmentShader,
};

function Planet({
  body,
  state,
  registry,
}: {
  body: Body;
  state: AgentSnapshot['state'];
  registry: Map<string, THREE.Vector3>;
}) {
  const group = useRef<THREE.Group>(null);
  const spin = useRef<THREE.Mesh>(null);
  const material = useRef<THREE.ShaderMaterial>(null);
  const halo = useRef<THREE.ShaderMaterial>(null);
  const angle = useRef(body.phase);

  const activity = state === 'working' ? 1 : state === 'degraded' ? 0.7 : state === 'idle' ? 0.18 : 0;

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uActivity: { value: 0 },
      uBase: { value: new THREE.Color(body.base) },
      uAccent: { value: new THREE.Color(body.accent) },
      uGlow: { value: new THREE.Color(state === 'degraded' ? '#ff4d1c' : body.glow) },
    }),
    [body.base, body.accent, body.glow, state],
  );

  const haloUniforms = useMemo(
    () => ({
      uActivity: { value: 0 },
      uGlow: { value: new THREE.Color(state === 'degraded' ? '#ff4d1c' : body.glow) },
    }),
    [body.glow, state],
  );

  useFrame((_, delta) => {
    if (!group.current) return;
    // A working agent's world visibly hurries along its orbit.
    angle.current += delta * body.speed * (1 + activity * 0.8);

    const x = Math.cos(angle.current) * body.orbit;
    const z = Math.sin(angle.current) * body.orbit;
    const y = Math.sin(angle.current) * body.tilt;
    group.current.position.set(x, y, z);
    registry.set(body.id, group.current.position.clone());

    if (spin.current) spin.current.rotation.y += delta * 0.25;
    if (material.current) {
      const u = material.current.uniforms;
      u.uTime.value += delta;
      u.uActivity.value += (activity - u.uActivity.value) * Math.min(1, delta * 2);
    }
    if (halo.current) {
      const u = halo.current.uniforms;
      u.uActivity.value += (activity - u.uActivity.value) * Math.min(1, delta * 2);
    }
  });

  return (
    <group ref={group}>
      <mesh ref={spin}>
        <sphereGeometry args={[body.radius, 48, 48]} />
        <shaderMaterial
          ref={material}
          uniforms={uniforms}
          vertexShader={planetVertexShader}
          fragmentShader={FRAGMENTS[body.surface]}
        />
      </mesh>

      <mesh scale={1.18}>
        <sphereGeometry args={[body.radius, 32, 32]} />
        <shaderMaterial
          ref={halo}
          uniforms={haloUniforms}
          vertexShader={atmosphereVertexShader}
          fragmentShader={atmosphereFragmentShader}
          transparent
          side={THREE.BackSide}
          blending={THREE.AdditiveBlending}
          depthWrite={false}
        />
      </mesh>

      {body.moons > 0 ? <Moon distance={body.radius * 2.4} /> : null}
    </group>
  );
}

function Moon({ distance }: { distance: number }) {
  const ref = useRef<THREE.Mesh>(null);
  const angle = useRef(Math.random() * Math.PI * 2);

  useFrame((_, delta) => {
    if (!ref.current) return;
    angle.current += delta * 0.9;
    ref.current.position.set(
      Math.cos(angle.current) * distance,
      Math.sin(angle.current) * distance * 0.3,
      Math.sin(angle.current) * distance,
    );
  });

  return (
    <mesh ref={ref}>
      <sphereGeometry args={[0.035, 16, 16]} />
      <meshBasicMaterial color="#9a8a7a" />
    </mesh>
  );
}

function OrbitPath({ radius, lit }: { radius: number; lit: boolean }) {
  return (
    <mesh rotation={[Math.PI / 2, 0, 0]}>
      <ringGeometry args={[radius - 0.006, radius + 0.006, 200]} />
      <meshBasicMaterial
        color={lit ? '#ffb000' : '#8a5a1a'}
        transparent
        opacity={lit ? 0.75 : 0.34}
        side={THREE.DoubleSide}
        depthWrite={false}
      />
    </mesh>
  );
}

/**
 * The star at the centre — the same surface as the Corona view, so switching between
 * the two reads as zooming out from one object rather than as two different suns.
 */
function Star({ health }: { health: number }) {
  const mesh = useRef<THREE.Mesh>(null);
  const material = useRef<THREE.ShaderMaterial>(null);

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uChurn: { value: 0.25 },
      uHealth: { value: health },
      uPulse: { value: 0 },
      uVoice: { value: 0 },
      uSpotCount: { value: 0 },
      uSpots: { value: Array.from({ length: MAX_SPOTS }, () => new THREE.Vector4()) },
      uUmbra: { value: new THREE.Color('#0a0705') },
      uChromosphere: { value: new THREE.Color('#ff4d1c') },
      uPhotosphere: { value: new THREE.Color('#ffb000') },
      uCorona: { value: new THREE.Color('#fff6e0') },
      uPlasma: { value: new THREE.Color('#7b4bff') },
    }),
    [health],
  );

  useFrame((_, delta) => {
    if (mesh.current) mesh.current.rotation.y += delta * 0.06;
    if (material.current) material.current.uniforms.uTime.value += delta;
  });

  return (
    <group>
      <mesh ref={mesh}>
        <sphereGeometry args={[1.15, 96, 96]} />
        <shaderMaterial
          ref={material}
          uniforms={uniforms}
          vertexShader={sunVertexShader}
          fragmentShader={sunFragmentShader}
        />
      </mesh>
      <mesh scale={1.7}>
        <sphereGeometry args={[1.15, 32, 32]} />
        <shaderMaterial
          uniforms={{
            uGlow: { value: new THREE.Color('#ff8a2b') },
            uActivity: { value: health },
          }}
          vertexShader={atmosphereVertexShader}
          fragmentShader={atmosphereFragmentShader}
          transparent
          side={THREE.BackSide}
          blending={THREE.AdditiveBlending}
          depthWrite={false}
        />
      </mesh>
      <pointLight intensity={40} distance={60} color="#ffb000" />
    </group>
  );
}

/**
 * Camera flight.
 *
 * Eases toward a vantage point beside the focused planet, or back to a system-wide
 * view when nothing is working. Easing rather than cutting matters: a cut loses the
 * spatial relationship, and the whole point is that you learn where each agent lives.
 */
function Flight({
  focus,
  registry,
}: {
  focus: string | null;
  registry: Map<string, THREE.Vector3>;
}) {
  const { camera } = useThree();
  const target = useRef(new THREE.Vector3(0, 0, 0));
  const desired = useRef(new THREE.Vector3(0, 7, 15));

  useFrame((_, delta) => {
    const planet = focus ? registry.get(focus) : null;

    if (planet) {
      // Stand off along the radial direction so the star stays in frame behind it.
      const outward = planet.clone().normalize();
      desired.current.copy(planet).add(outward.multiplyScalar(1.9)).add(new THREE.Vector3(0, 0.9, 0));
      target.current.lerp(planet, Math.min(1, delta * 2.2));
    } else {
      desired.current.set(0, 5.6, 12.8);
      target.current.lerp(new THREE.Vector3(0, 0, 0), Math.min(1, delta * 1.6));
    }

    camera.position.lerp(desired.current, Math.min(1, delta * (planet ? 1.5 : 0.9)));
    camera.lookAt(target.current);
  });

  return null;
}

function Starfield() {
  const points = useMemo(() => {
    const positions = new Float32Array(1400 * 3);
    for (let i = 0; i < 1400; i++) {
      // Rejection-free shell sampling: normalise a gaussian-ish vector out to a radius.
      const v = new THREE.Vector3(
        Math.random() - 0.5,
        Math.random() - 0.5,
        Math.random() - 0.5,
      ).normalize().multiplyScalar(40 + Math.random() * 60);
      positions.set([v.x, v.y, v.z], i * 3);
    }
    return positions;
  }, []);

  return (
    <points>
      <bufferGeometry>
        <bufferAttribute attach="attributes-position" args={[points, 3]} />
      </bufferGeometry>
      <pointsMaterial size={0.09} color="#ffe9a8" transparent opacity={0.55} sizeAttenuation />
    </points>
  );
}

export function Orrery({
  agents,
  health,
  focus,
}: {
  agents: AgentSnapshot[];
  health: number;
  focus: string | null;
}) {
  const registry = useMemo(() => new Map<string, THREE.Vector3>(), []);
  const system = useMemo(() => bodies(agents), [agents]);
  const stateOf = useMemo(
    () => new Map(agents.map((a) => [a.id, a.state])),
    [agents],
  );

  const reduced =
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  return (
    <Canvas
      dpr={[1, 2]}
      camera={{ fov: 42, position: [0, 5.6, 12.8], far: 200 }}
      gl={{ antialias: true, alpha: true, powerPreference: 'high-performance' }}
      frameloop={reduced ? 'demand' : 'always'}
    >
      <Starfield />
      <Star health={health} />
      <Flight focus={focus} registry={registry} />

      {system.map((body) => (
        <OrbitPath key={`orbit-${body.id}`} radius={body.orbit} lit={focus === body.id} />
      ))}

      {system.map((body) => (
        <Planet
          key={body.id}
          body={body}
          state={stateOf.get(body.id) ?? 'offline'}
          registry={registry}
        />
      ))}
    </Canvas>
  );
}
