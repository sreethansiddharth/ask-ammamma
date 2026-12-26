// Draws a muggu (kolam): dots first, then one unbroken line woven around them, as on the floor.
// Each ring is one answer. ring(i, 0..1) draws that much of it.
// A ring is [dots, radius, height]. An odd number of dots makes the line close after two turns.
function muggu(rings = [[9, 121, 19], [15, 153, 17], [21, 181, 14]]) {
  const make = (tag, props) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(props)) node.setAttribute(k, v);
    return node;
  };
  const svg = make("svg", { viewBox: "-200 -200 400 400", class: "muggu", "aria-hidden": "true" });
  const paths = rings.map(([dots, radius, height]) => {
    let line = "";
    const steps = dots * 48;
    for (let i = 0; i <= steps; i++) {
      const t = (i / steps) * 4 * Math.PI, r = radius + height * Math.sin(dots * t / 2 + Math.PI / 2);
      line += `${i ? "L" : "M"}${(r * Math.sin(t)).toFixed(1)} ${(-r * Math.cos(t)).toFixed(1)}`;
    }
    for (let i = 0; i < dots; i++) {
      const t = (i / dots) * 2 * Math.PI;
      svg.append(make("circle", { cx: (radius * Math.sin(t)).toFixed(1), cy: (-radius * Math.cos(t)).toFixed(1), r: 3.2 }));
    }
    const path = make("path", { d: line, pathLength: 1 });
    svg.append(path);
    return path;
  });
  svg.ring = (i, part, live = false) => {
    if (!paths[i]) return;
    paths[i].classList.toggle("live", live);
    paths[i].style.strokeDashoffset = 1 - part;
  };
  svg.all = (part) => paths.forEach((_, i) => svg.ring(i, part));
  return svg;
}
// A small one for each story. The same story always gets the same pattern.
function storyMuggu(id) {
  let n = 7;
  for (const c of id) n = (n * 31 + c.charCodeAt(0)) >>> 0;
  const inner = [5, 7, 9][n % 3], outer = [9, 11, 13][(n >>> 3) % 3];
  const svg = muggu([[inner, 62, 46], [outer, 146, 38]]);
  svg.all(1);
  return svg;
}
