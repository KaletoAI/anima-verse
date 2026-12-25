import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const { build } = createRequire(new URL('../frontend/package.json', import.meta.url))('esbuild');
const props = fileURLToPath(new URL('../frontend/src/tabs/props/', import.meta.url));

/** The real pure modules of the prop editor (tabs/props/<name>.ts) for a smoke, as {name: exports}. The bundler follows
 * their imports, so a module that starts to use another one needs no change here. All names share one bundle: one copy
 * of every module. Not for components: nothing is stubbed. */
export async function loadPropModules(...names) {
  const { outputFiles } = await build({ bundle: true, write: false, format: 'esm', target: 'es2022', logLevel: 'silent',
    stdin: { resolveDir: props, contents: names.map(name => `export * as ${name} from './${name}.ts';`).join('\n') } });
  return import('data:text/javascript;base64,' + Buffer.from(outputFiles[0].contents).toString('base64'));
}
