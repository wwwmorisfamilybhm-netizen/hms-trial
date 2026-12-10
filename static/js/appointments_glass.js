(() => {
  const finePointer = window.matchMedia(
    "(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)",
  );
  if (!finePointer.matches) return;

  const surfaces = document.querySelectorAll(".apt-spot");
  if (!surfaces.length) return;

  for (const surface of surfaces) {
    const move = (event) => {
      if (event.pointerType !== "mouse") return;
      const bounds = surface.getBoundingClientRect();
      surface.style.setProperty("--apt-mx", `${event.clientX - bounds.left}px`);
      surface.style.setProperty("--apt-my", `${event.clientY - bounds.top}px`);
    };

    surface.addEventListener("pointerenter", move);
    surface.addEventListener("pointermove", move);
  }
})();
