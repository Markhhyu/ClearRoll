// Use an installed copy of the product desktop dependencies.
const path = require('node:path');
const modules = path.resolve(process.argv[2] || '../../../desktop/node_modules');
const esbuild = require(path.join(modules, 'esbuild'));
esbuild.buildSync({
  entryPoints: [path.join(__dirname,'frontend.jsx')],
  bundle: true, minify:true, define:{'process.env.NODE_ENV':'"production"'},
  nodePaths:[modules], outfile:path.join(__dirname,'web/app.js')
});
