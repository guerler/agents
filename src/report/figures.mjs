import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

const [page, out] = process.argv.slice(2);
const require = createRequire(path.join(process.env.OLIT_ROOT, "package.json"));
const { chromium } = require("playwright");

const browser = await chromium.launch();
const view = await browser.newPage({ viewport: { width: 1280, height: 900 }, colorScheme: "light" });
const errors = [];
view.on("pageerror", (error) => errors.push(String(error)));
await view.goto("file://" + path.resolve(page));

const figures = await view.evaluate(() => {
  const NS = "http://www.w3.org/2000/svg";
  const STYLED = ["fill", "fill-opacity", "stroke", "stroke-width", "stroke-linecap", "stroke-dasharray", "opacity"];
  const TEXT = ["font-family", "font-size", "font-weight"];
  const measure = document.createElementNS(NS, "svg");
  measure.style.position = "absolute";
  measure.style.visibility = "hidden";
  document.body.appendChild(measure);
  const width = (text, font) => {
    const node = document.createElementNS(NS, "text");
    node.setAttribute("font-family", font.family);
    node.setAttribute("font-size", font.size);
    node.textContent = text;
    measure.appendChild(node);
    const length = node.getComputedTextLength();
    node.remove();
    return length;
  };
  const inline = (source, copy) => {
    const style = getComputedStyle(source);
    const names = source.tagName === "text" ? [...STYLED, ...TEXT] : STYLED;
    copy.setAttribute("style", names.map((name) => `${name}:${style.getPropertyValue(name)}`).join(";"));
    copy.removeAttribute("class");
    [...source.children].forEach((child, index) => inline(child, copy.children[index]));
  };
  return [...document.querySelectorAll(".panel[id]")].map((panel) => {
    const chart = panel.querySelector("svg");
    const box = chart.viewBox.baseVal;
    const copy = chart.cloneNode(true);
    inline(chart, copy);
    copy.querySelectorAll("rect").forEach((rect) => {
      if (rect.getAttribute("fill") === "transparent") rect.remove();
    });
    const sample = getComputedStyle(panel.querySelector(".legend span") || panel);
    const font = { family: sample.fontFamily, size: 11 };
    const color = getComputedStyle(panel).color;
    const entries = [...panel.querySelectorAll(".legend span")].map((span) => ({
      text: span.textContent,
      color: getComputedStyle(span, "::before").backgroundColor,
    }));
    const lines = [[]];
    let x = 0;
    entries.forEach((entry) => {
      const step = 14 + width(entry.text, font) + 14;
      if (x && x + step > box.width) {
        lines.push([]);
        x = 0;
      }
      lines[lines.length - 1].push({ ...entry, x });
      x += step;
    });
    const legendH = entries.length ? lines.length * 18 + 6 : 0;
    const figure = document.createElementNS(NS, "svg");
    figure.setAttribute("xmlns", NS);
    figure.setAttribute("width", box.width);
    figure.setAttribute("height", box.height + legendH);
    figure.setAttribute("viewBox", `0 0 ${box.width} ${box.height + legendH}`);
    lines.forEach((line, row) =>
      line.forEach((entry) => {
        const dot = document.createElementNS(NS, "circle");
        dot.setAttribute("cx", entry.x + 5);
        dot.setAttribute("cy", row * 18 + 9);
        dot.setAttribute("r", 4.5);
        dot.setAttribute("fill", entry.color);
        figure.appendChild(dot);
        const label = document.createElementNS(NS, "text");
        label.setAttribute("x", entry.x + 14);
        label.setAttribute("y", row * 18 + 13);
        label.setAttribute("style", `font-family:${font.family};font-size:${font.size}px;fill:${color}`);
        label.textContent = entry.text;
        figure.appendChild(label);
      }),
    );
    const body = document.createElementNS(NS, "g");
    body.setAttribute("transform", `translate(0 ${legendH})`);
    copy.querySelectorAll(":scope > *").forEach((child) => body.appendChild(child));
    figure.appendChild(body);
    return { name: panel.id.replace(/-panel$/, ""), svg: new XMLSerializer().serializeToString(figure) };
  });
});
await browser.close();
mkdirSync(out, { recursive: true });
const written = figures.map((figure) => {
  const file = path.join(out, `${figure.name}.svg`);
  writeFileSync(file, figure.svg + "\n");
  return file;
});
process.stdout.write(JSON.stringify({ written, errors }) + "\n");
process.exit(errors.length ? 1 : 0);
