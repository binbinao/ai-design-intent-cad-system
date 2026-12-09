/**
 * The viewer: three.js scene setup, orbit controls, GLB loading.
 *
 * This is the whole of the frontend's relationship with geometry — it loads what
 * the server exported and frames it. There is deliberately no size, mass, draft
 * or thickness calculation here: those numbers arrive from the API and are only
 * formatted for display. ADR-0013 makes this a trust boundary, not a style
 * preference.
 */

import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

export type Viewer = {
  show(glbUrl: string): Promise<void>;
  /**
   * Light up the named patches and dim everything else.
   *
   * Highlights are found by material name: the deriver paints each violation's
   * face with its own material, so the GLB itself carries the answer to "which
   * triangle is the thin wall" — the viewer reads that, it never computes a
   * thickness.
   */
  highlight(materials: string[]): void;
  clear(): void;
  dispose(): void;
};

export function createViewer(canvas: HTMLCanvasElement): Viewer {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0x15181c);

  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 20000);
  camera.position.set(220, 160, 220);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;

  scene.add(new THREE.HemisphereLight(0xffffff, 0x30343a, 1.1));
  const key = new THREE.DirectionalLight(0xffffff, 1.6);
  key.position.set(1, 1.4, 0.9);
  scene.add(key);
  const fill = new THREE.DirectionalLight(0xffffff, 0.5);
  fill.position.set(-1, -0.4, -0.8);
  scene.add(fill);

  const grid = new THREE.GridHelper(600, 24, 0x2f353d, 0x23272d);
  scene.add(grid);

  const loader = new GLTFLoader();
  let current: THREE.Object3D | null = null;
  let disposed = false;
  /**
   * The materials the GLB arrived with, so a highlight can be undone exactly.
   *
   * Cloning the original material per mesh is what makes the dimming reversible:
   * turning a highlight off restores the file's own material rather than trying
   * to reconstruct its colour.
   */
  const original = new Map<THREE.Mesh, THREE.Material | THREE.Material[]>();

  function resize(): void {
    const width = canvas.clientWidth || 1;
    const height = canvas.clientHeight || 1;
    renderer.setSize(width, height, false);
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
  }

  const observer = new ResizeObserver(resize);
  observer.observe(canvas);
  resize();

  function frame(object: THREE.Object3D): void {
    const box = new THREE.Box3().setFromObject(object);
    if (box.isEmpty()) return;

    const size = box.getSize(new THREE.Vector3());
    const center = box.getCenter(new THREE.Vector3());
    const radius = Math.max(size.x, size.y, size.z) || 1;

    controls.target.copy(center);
    const distance = radius * 2.1;
    camera.position
      .copy(center)
      .add(new THREE.Vector3(1, 0.75, 1).normalize().multiplyScalar(distance));
    camera.near = Math.max(radius / 500, 0.1);
    camera.far = radius * 40;
    camera.updateProjectionMatrix();
    controls.update();

    grid.position.set(center.x, box.min.y, center.z);
    grid.scale.setScalar(Math.max(radius / 200, 0.2));
  }

  function disposeCurrent(): void {
    if (!current) return;
    current.traverse((child) => {
      const mesh = child as THREE.Mesh;
      if (mesh.geometry) mesh.geometry.dispose();
      const material = mesh.material as THREE.Material | THREE.Material[] | undefined;
      if (Array.isArray(material)) material.forEach((entry) => entry.dispose());
      else material?.dispose();
    });
    scene.remove(current);
    current = null;
    original.clear();
  }

  /**
   * One mesh's material per material name, because glTF puts each material on
   * its own primitive and three.js turns those into children of one mesh.
   */
  function forEachMesh(visit: (mesh: THREE.Mesh) => void): void {
    current?.traverse((child) => {
      const mesh = child as THREE.Mesh;
      if (mesh.isMesh) visit(mesh);
    });
  }

  function rememberOriginals(): void {
    original.clear();
    forEachMesh((mesh) => {
      const source = mesh.material;
      if (!source) return;
      original.set(
        mesh,
        Array.isArray(source)
          ? source.map((entry) => entry.clone())
          : source.clone(),
      );
    });
  }

  function restore(): void {
    forEachMesh((mesh) => {
      const saved = original.get(mesh);
      if (saved) mesh.material = saved;
    });
  }
  /**
   * Dim what is not highlighted, so the offending patch reads as the subject.
   *
   * Material names are compared as a set: the GLB may split a body into several
   * primitives (one per material), and the highlighted one is whichever carries
   * the violation's name.
   */
  function emphasise(names: Set<string>): void {
    if (names.size === 0) {
      restore();
      return;
    }
    forEachMesh((mesh) => {
      const saved = original.get(mesh);
      if (!saved) return;
      const list = Array.isArray(saved) ? saved : [saved];
      const cloned = list.map((entry) => {
        const copy = entry.clone();
        if (!names.has(copy.name)) {
          const faded = copy as THREE.MeshStandardMaterial;
          faded.transparent = true;
          faded.opacity = 0.18;
          faded.depthWrite = false;
        }
        return copy;
      });
      const first = cloned[0];
      if (!first) return;
      mesh.material = Array.isArray(saved) ? cloned : first;
    });
  }

  function animate(): void {
    if (disposed) return;
    requestAnimationFrame(animate);
    controls.update();
    renderer.render(scene, camera);
  }
  requestAnimationFrame(animate);

  return {
    async show(glbUrl: string): Promise<void> {
      const gltf = await loader.loadAsync(glbUrl);
      disposeCurrent();
      current = gltf.scene;
      scene.add(current);
      rememberOriginals();
      frame(current);
    },
    highlight(materials: string[]): void {
      emphasise(new Set(materials));
    },
    clear(): void {
      disposeCurrent();
    },
    dispose(): void {
      disposed = true;
      observer.disconnect();
      controls.dispose();
      disposeCurrent();
      renderer.dispose();
    },
  };
}
