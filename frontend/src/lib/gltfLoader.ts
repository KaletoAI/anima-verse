import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js'
import { MeshoptDecoder } from 'three/examples/jsm/libs/meshopt_decoder.module.js'
import { bodyUnderLoaderPlugin } from '@anima/scene-render'

/** Imported lazily by model previews, keeping three out of the initial UI. Registers the hidden body under the
 *  clothing (`body_under`) with the drawn body, for the cloth motion (`bindClothMotion`). */
export function createGLTFLoader(): GLTFLoader {
  const loader = new GLTFLoader().setMeshoptDecoder(MeshoptDecoder)
  loader.register((parser) => bodyUnderLoaderPlugin(parser as unknown as Parameters<typeof bodyUnderLoaderPlugin>[0]) as never)
  return loader
}
