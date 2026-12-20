import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const modules = path.join(process.argv[2], "node_modules");
const vega = await import(pathToFileURL(path.join(modules, "vega", "build", "vega.module.js")).href);
const vl = await import(pathToFileURL(path.join(modules, "vega-lite", "build", "index.js")).href);
const DISPLAYED = /\/api\/datasets\/([^/?]+)\/display/;

const { spec, files } = JSON.parse(fs.readFileSync(0, "utf8"));
const loader = vega.loader();
loader.load = async (url) => {
  const id = DISPLAYED.exec(url)?.[1];
  if (!id || !files[id]) throw new Error(`not served: ${url}`);
  return fs.readFileSync(files[id], "utf8");
};
const answer = { placed: { x: 0, y: 0 } };
try {
  const view = new vega.View(vega.parse(vl.compile(spec).spec), { renderer: "none", loader });
  await view.runAsync();
  const walk = (node) => {
    for (const item of node.items || []) {
      if (node.role === "mark" && node.marktype !== "group") {
        for (const channel of ["x", "y"]) {
          if (Number.isFinite(item[channel])) answer.placed[channel] += 1;
        }
      }
      walk(item);
    }
  };
  walk(view.scenegraph().root);
  view.finalize();
} catch (error) {
  answer.error = String(error?.message || error);
}
process.stdout.write(JSON.stringify(answer) + "\n");
