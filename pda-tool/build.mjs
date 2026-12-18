// 把页面和 USB 库打包成一个独立的 HTML 文件：node build.mjs
import { build } from 'esbuild';
import { readFileSync, writeFileSync } from 'node:fs';

const here = new URL('.', import.meta.url).pathname;
const result = await build({
    entryPoints: [here + 'src/main.js'],
    bundle: true,
    format: 'iife',
    target: 'chrome110',
    minify: true,
    write: false,
    legalComments: 'eof',
});
const js = result.outputFiles[0].text.replace(/<\/script/gi, '<\\/script');
const page = readFileSync(here + 'src/page.html', 'utf8').replace('/*BUNDLE*/', () => js);
writeFileSync(here + 'BOL推送到PDA.html', page);
console.log('built', (page.length / 1024).toFixed(0) + ' KB');
