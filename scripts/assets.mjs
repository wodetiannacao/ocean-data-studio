import {mkdir,copyFile} from 'node:fs/promises';
for(const p of ['ocean/static/vendor','ocean/maps'])await mkdir(p,{recursive:true});
for(const [src,dst] of Object.entries({'vue/dist/vue.global.prod.js':'static/vendor/vue.min.js','vue/LICENSE':'static/vendor/vue.LICENSE','plotly.js-dist-min/plotly.min.js':'static/vendor/plotly.min.js','plotly.js-dist-min/LICENSE':'static/vendor/plotly.LICENSE','world-atlas/land-50m.json':'maps/land-50m.json','world-atlas/LICENSE':'maps/LICENSE'}))await copyFile('node_modules/'+src,'ocean/'+dst)
