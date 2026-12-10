(() => {
  const hoverMotion = window.matchMedia(
    "(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)",
  );

  for (const surface of document.querySelectorAll("[data-pointer-spotlight] > *")) {
    const moveSpotlight = (event) => {
      if (event.pointerType !== "mouse" || !hoverMotion.matches) return;

      const bounds = surface.getBoundingClientRect();
      surface.style.setProperty("--rd-pointer-x", `${event.clientX - bounds.left}px`);
      surface.style.setProperty("--rd-pointer-y", `${event.clientY - bounds.top}px`);
    };

    surface.addEventListener("pointerenter", moveSpotlight);
    surface.addEventListener("pointermove", moveSpotlight);

    if (surface.parentElement.hasAttribute("data-pointer-press")) {
      surface.addEventListener("pointerdown", (event) => {
        if (event.pointerType === "touch" && event.isPrimary) {
          surface.setAttribute("data-pressed", "");
        }
      });

      for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
        surface.addEventListener(type, (event) => {
          if (event.isPrimary) surface.removeAttribute("data-pressed");
        });
      }
    }
  }
})();
