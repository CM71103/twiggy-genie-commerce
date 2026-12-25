import React from 'react';
import { createRoot } from 'react-dom/client';
import { SimplexNoise, DotGrid } from '@paper-design/shaders-react';

// The CSP in main.py and index.html pins the Paper ShaderMount stylesheet by hash.
function GenieScene({ moving }) {
  return <>
    <DotGrid className="sky-grid" width="100%" height="100%" maxPixelCount={900000}
      colorBack="#000000" colorFill="#ffffff" colorStroke="#ffaa00"
      shape="circle" size={2} gapX={32} gapY={32} strokeWidth={0} sizeRange={0} opacityRange={0} />
    <SimplexNoise className="sky-noise" width="100%" height="100%" maxPixelCount={480000}
      colors={["#4449cf", "#ffd1e0", "#f94346", "#ffd36b", "#ffffff"]}
      speed={moving ? 0.5 : 0} scale={0.6} stepsPerColor={2} softness={0} />
  </>;
}

function mountScenes() {
  const test = document.createElement('canvas').getContext('webgl2');
  if (!test) return;
  test.getExtension('WEBGL_lose_context')?.loseContext();
  const motion = matchMedia('(prefers-reduced-motion: reduce)');
  const roots = new Map();
  const visible = new Set();
  function refresh() {
    for (const [node, root] of roots) {
      root.render(<GenieScene moving={visible.has(node) && !document.hidden && !motion.matches} />);
    }
  }
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      const node = entry.target;
      if (entry.isIntersecting && entry.intersectionRatio > 0) {
        visible.add(node);
        if (!roots.has(node)) roots.set(node, createRoot(node));
      } else {
        visible.delete(node);
      }
    }
    refresh();
  });
  document.querySelectorAll('.shader-scene').forEach(node => observer.observe(node));
  document.addEventListener('visibilitychange', refresh);
  motion.addEventListener('change', refresh);
}

mountScenes();
