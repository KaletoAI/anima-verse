declare module 'threejs-tree-gen' {
  import type * as THREE from 'three'

  export interface TreeAssetRecord {
    name: string
    kind: string
    tags: readonly string[]
    collection?: string
  }

  export interface TreeBuildInput {
    species?: string
    seed?: number
    height?: number
    detail?: 'balanced' | 'closeup'
    habit?: string
    resolution?: 128 | 256 | 512 | 1024 | 2048
    barkResolution?: 0 | 256 | 512 | 1024 | 2048
    leaf?: string
    tips?: string
    bark?: string
    start?: number
    spread?: number
    bend?: number
    droop?: number
    density?: number
    branches?: number
    forks?: number
    flare?: number
    scars?: number
    weathering?: number
    radius?: number
  }

  export interface TreeStats {
    leaves: number
    triangles: number
  }

  export class ThreeJSTreeGen extends THREE.Group {
    constructor(input?: TreeBuildInput)
    recipe: Record<string, unknown>
    parameters: Record<string, unknown>
    stats: TreeStats
    bounds: THREE.Box3
    dispose(): void
  }

  export interface TreeLodGroup extends THREE.Group {
    stats: TreeStats
    dispose(): void
  }

  export const assetCatalog: readonly TreeAssetRecord[]
  export const options: {
    detail: readonly ('balanced' | 'closeup')[]
    habit: readonly string[]
    resolution: readonly (128 | 256 | 512 | 1024 | 2048)[]
  }

  export function rules(input?: TreeBuildInput): Record<string, unknown>
  export function createTree(input?: TreeBuildInput): ThreeJSTreeGen
  export function createMeshLOD(tree: ThreeJSTreeGen, factor: number): TreeLodGroup
}
