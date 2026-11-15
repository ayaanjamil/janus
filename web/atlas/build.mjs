// Builds public/atlas/app.html from ../viz/index.html: the same atlas the gateway serves at /atlas, reading MariaDB Cloud
// live through this site's /api proxy, with a Wikipedia skin (atlas/wiki.css) so it sits inside the Atlas page.
import { readFileSync, writeFileSync, mkdirSync, copyFileSync } from "node:fs";
const here = new URL(".", import.meta.url);
const src = readFileSync(new URL("../../viz/index.html", here), "utf8");
mkdirSync(new URL("../public/atlas/", here), { recursive: true });
const html = "<!doctype html><html lang=en><head><meta charset=utf-8>" +
  "<meta name=viewport content='width=device-width,initial-scale=1'>" +
  "<style>body{margin:0}[hidden]{display:none!important}</style>" +
  '<script>window.XL_LIVE=true;window.XL_API="/api/atlas/"</script>' +
  src.replace('<script src="data.js"></script>', "").replace("</style>", "</style>\n<link rel=\"stylesheet\" href=\"wiki.css\">");
if (html === src || !html.includes("wiki.css")) throw new Error("atlas page changed shape; update build.mjs");
writeFileSync(new URL("../public/atlas/app.html", here), html);
copyFileSync(new URL("wiki.css", here), new URL("../public/atlas/wiki.css", here));
copyFileSync(new URL("index.html", here), new URL("../public/atlas/index.html", here));
console.log("built public/atlas/");
