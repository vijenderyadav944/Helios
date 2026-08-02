/**
 * The Corona — the signature element.
 *
 * A WebGL star at the centre of the HUD whose surface is the machine's state. The
 * scene holds the sun, its halo, the loop prominences arcing off the limb, and one
 * hairline ring establishing the ecliptic plane. Nothing else — everything quiet
 * around the one bold thing.
 *
 * Prominences come in two kinds. Ambient ones are always there, because a real sun is
 * never entirely quiet and a perfectly smooth limb reads as a CG ball. Agent
 * prominences erupt from the sector of whichever agent is working, so over a session
 * you learn where each one lives on the star.
 */

import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { useEffect, useMemo, useRef } from 'react';
import * as THREE from 'three';

import {
  MAX_SPOTS,
  coronaFragmentShader,
  coronaVertexShader,
  sunFragmentShader,
  sunVertexShader,
} from './sunShader';
import type { Flare, Spot } from '../lib/types';

const SUN_RADIUS = 1;
const HALO_RADIUS = 1.5;
const AMBIENT_PROMINENCES = 7;

/** Read a palette value out of CSS so the scene follows the theme. */
function cssColor(name: string, fallback: string): THREE.Color {
  if (typeof window === 'undefined') return new THREE.Color(fallback);
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  try {
    return new THREE.Color(value || fallback);
  } catch {
    return new THREE.Color(fallback);
  }
}

/**
 * Sunspots sit in the royal zone — real spots cluster between about 5 and 30 degrees
 * of latitude rather than scattering evenly, and following that makes the star read
 * as a star instead of a noise ball.
 */
function spotDirection(sector: number, seed: number): THREE.Vector3 {
  const longitude = sector * Math.PI * 2;
  const hemisphere = seed % 2 === 0 ? 1 : -1;
  const latitude = hemisphere * (0.09 + ((seed * 0.618) % 1) * 0.42);
  return new THREE.Vector3(
    Math.cos(latitude) * Math.cos(longitude),
    Math.sin(latitude),
    Math.cos(latitude) * Math.sin(longitude),
  ).normalize();
}

function hash(text: string): number {
  let h = 0;
  for (let i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) | 0;
  return Math.abs(h);
}

interface SceneProps {
  churn: number;
  health: number;
  spots: Spot[];
  flares: Flare[];
  pulse: number;
  voice: number;
}

function Sun({ churn, health, spots, pulse, voice }: Omit<SceneProps, 'flares'>) {
  const material = useRef<THREE.ShaderMaterial>(null);
  const mesh = useRef<THREE.Mesh>(null);

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uChurn: { value: 0 },
      uHealth: { value: 1 },
      uPulse: { value: 0 },
      uVoice: { value: 0 },
      uSpotCount: { value: 0 },
      uSpots: { value: Array.from({ length: MAX_SPOTS }, () => new THREE.Vector4()) },
      uUmbra: { value: cssColor('--umbra', '#0a0705') },
      uChromosphere: { value: cssColor('--chromosphere', '#ff4d1c') },
      uPhotosphere: { value: cssColor('--photosphere', '#ffb000') },
      uCorona: { value: cssColor('--corona', '#fff6e0') },
      uPlasma: { value: cssColor('--plasma', '#7b4bff') },
    }),
    [],
  );

  useEffect(() => {
    const list = uniforms.uSpots.value as THREE.Vector4[];
    spots.slice(0, MAX_SPOTS).forEach((spot, i) => {
      const dir = spotDirection(spot.sector, hash(spot.id));
      // Critical problems make bigger spots. The size is the severity.
      const radius = spot.severity === 'critical' ? 0.46 : 0.32;
      list[i].set(dir.x, dir.y, dir.z, radius);
    });
    uniforms.uSpotCount.value = Math.min(spots.length, MAX_SPOTS);
  }, [spots, uniforms]);

  useFrame((_, delta) => {
    if (!material.current || !mesh.current) return;
    const u = material.current.uniforms;
    u.uTime.value += delta;
    // Ease toward the target so a load spike doesn't snap the surface.
    u.uChurn.value += (churn - u.uChurn.value) * Math.min(1, delta * 1.6);
    u.uHealth.value += (health - u.uHealth.value) * Math.min(1, delta * 1.6);
    u.uPulse.value += (pulse - u.uPulse.value) * Math.min(1, delta * 6);
    u.uVoice.value += (voice - u.uVoice.value) * Math.min(1, delta * 4);
    // One rotation every ~2 minutes. Slow enough to feel geological.
    mesh.current.rotation.y += delta * 0.052;
  });

  return (
    <mesh ref={mesh}>
      <sphereGeometry args={[SUN_RADIUS, 160, 160]} />
      <shaderMaterial
        ref={material}
        uniforms={uniforms}
        vertexShader={sunVertexShader}
        fragmentShader={sunFragmentShader}
      />
    </mesh>
  );
}

function Halo({ health, voice }: { health: number; voice: number }) {
  const material = useRef<THREE.ShaderMaterial>(null);

  const uniforms = useMemo(
    () => ({
      uTime: { value: 0 },
      uHealth: { value: 1 },
      uVoice: { value: 0 },
      uPhotosphere: { value: cssColor('--photosphere', '#ffb000') },
      uChromosphere: { value: cssColor('--chromosphere', '#ff4d1c') },
      uPlasma: { value: cssColor('--plasma', '#7b4bff') },
    }),
    [],
  );

  useFrame((_, delta) => {
    if (!material.current) return;
    const u = material.current.uniforms;
    u.uTime.value += delta;
    u.uHealth.value += (health - u.uHealth.value) * Math.min(1, delta * 1.6);
    u.uVoice.value += (voice - u.uVoice.value) * Math.min(1, delta * 4);
  });

  return (
    <mesh>
      <sphereGeometry args={[HALO_RADIUS, 64, 64]} />
      <shaderMaterial
        ref={material}
        uniforms={uniforms}
        vertexShader={coronaVertexShader}
        fragmentShader={coronaFragmentShader}
        transparent
        side={THREE.BackSide}
        blending={THREE.AdditiveBlending}
        depthWrite={false}
      />
    </mesh>
  );
}

/**
 * A loop prominence: plasma following a magnetic field line out of the surface and
 * back. Drawn as several nested strands rather than one tube, because real prominences
 * are bundles of field lines and a single clean arc reads as a wireframe.
 */
function Prominence({
  sector,
  seed,
  tone,
  duration,
  ambient = false,
}: {
  sector: number;
  seed: number;
  tone: Flare['tone'];
  duration: number;
  ambient?: boolean;
}) {
  const group = useRef<THREE.Group>(null);
  const strands = useRef<THREE.Mesh[]>([]);
  const life = useRef(ambient ? Math.random() : 0);

  const { position, quaternion, scale, tilt } = useMemo(() => {
    const dir = spotDirection(sector, seed);
    const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir);
    return {
      position: dir.clone().multiplyScalar(SUN_RADIUS * 0.94),
      quaternion: q,
      scale: 0.55 + ((seed * 0.37) % 1) * 0.5,
      tilt: ((seed * 0.61) % 1 - 0.5) * 1.1,
    };
  }, [sector, seed]);

  const color = useMemo(
    () =>
      tone === 'think'
        ? cssColor('--plasma', '#7b4bff')
        : tone === 'danger'
          ? cssColor('--chromosphere', '#ff4d1c')
          : cssColor('--photosphere', '#ffb000'),
    [tone],
  );

  useFrame((_, delta) => {
    if (!group.current) return;
    life.current += delta / duration;
    if (ambient && life.current > 1) life.current = 0;

    const t = Math.min(life.current, 1);
    // Fast rise, slow decay — the shape of an actual eruption.
    const rise = Math.min(1, t / 0.18);
    const decay = 1 - Math.max(0, (t - 0.3) / 0.7);
    const envelope = Math.max(0, rise * decay);

    group.current.scale.setScalar(scale * (0.45 + envelope * 0.75));

    strands.current.forEach((mesh, index) => {
      if (!mesh) return;
      const material = mesh.material as THREE.MeshBasicMaterial;
      const offset = 1 - index * 0.22;
      material.opacity = envelope * offset * (ambient ? 0.75 : 1.0);
    });
  });

  return (
    <group ref={group} position={position} quaternion={quaternion}>
      <group rotation={[Math.PI / 2, tilt, 0]}>
        {[0, 1, 2].map((index) => (
          <mesh
            key={index}
            ref={(node) => {
              if (node) strands.current[index] = node;
            }}
            scale={[1 - index * 0.16, 1 - index * 0.16, 1]}
          >
            <torusGeometry args={[0.42, 0.011 + index * 0.004, 8, 72, Math.PI]} />
            <meshBasicMaterial
              color={color}
              transparent
              opacity={0}
              blending={THREE.AdditiveBlending}
              depthWrite={false}
            />
          </mesh>
        ))}
      </group>
    </group>
  );
}

/** The ecliptic: one hairline establishing the plane the agents orbit in. */
function EclipticRing() {
  const color = useMemo(() => cssColor('--photosphere', '#ffb000'), []);
  return (
    <mesh rotation={[Math.PI / 2, 0, 0]}>
      <ringGeometry args={[1.94, 1.948, 180]} />
      <meshBasicMaterial
        color={color}
        transparent
        opacity={0.14}
        side={THREE.DoubleSide}
        depthWrite={false}
      />
    </mesh>
  );
}

/** Keeps the star filling the stage as the panel resizes. */
function Framing() {
  const { camera, size } = useThree();
  useEffect(() => {
    const aspect = size.width / Math.max(size.height, 1);
    const distance = aspect < 1 ? 4.6 : 3.9;
    camera.position.set(0, 0.42, distance);
    camera.lookAt(0, 0, 0);
  }, [camera, size]);
  return null;
}

export function Corona(props: SceneProps) {
  const reduced =
    typeof window !== 'undefined' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const ambient = useMemo(
    () =>
      Array.from({ length: AMBIENT_PROMINENCES }, (_, i) => ({
        id: `ambient-${i}`,
        sector: (i + 0.5) / AMBIENT_PROMINENCES,
        seed: 1000 + i * 137,
        duration: 16 + i * 3.5,
      })),
    [],
  );

  return (
    <Canvas
      dpr={[1, 2]}
      camera={{ fov: 34, position: [0, 0.42, 3.9] }}
      gl={{ antialias: true, alpha: true, powerPreference: 'high-performance' }}
      frameloop={reduced ? 'demand' : 'always'}
    >
      <Framing />
      <Sun
        churn={props.churn}
        health={props.health}
        spots={props.spots}
        pulse={props.pulse}
        voice={props.voice}
      />
      <Halo health={props.health} voice={props.voice} />
      <EclipticRing />

      {!reduced && (
        <>
          {ambient.map((p) => (
            <Prominence
              key={p.id}
              sector={p.sector}
              seed={p.seed}
              tone="normal"
              duration={p.duration}
              ambient
            />
          ))}
          {props.flares.map((flare) => (
            <Prominence
              key={flare.id}
              sector={flare.sector}
              seed={hash(flare.id)}
              tone={flare.tone}
              duration={flare.duration}
            />
          ))}
        </>
      )}
    </Canvas>
  );
}
