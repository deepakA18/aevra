import { useLayoutEffect, useRef, useState } from "react";

export function DeskDivider({ axis }: { axis: "width" | "height" }) {
  const horizontal = axis === "width";
  const start = useRef({ pointer: 0, size: 0 });
  const divider = useRef<HTMLDivElement>(null);
  const [percent, setPercent] = useState(50);
  const property = horizontal ? "--market-width" : "--market-height";
  function measure(handle: HTMLElement) {
    const desk = handle.closest<HTMLElement>(".trade-layout")!;
    const frame = handle.closest<HTMLElement>(".market-frame")!;
    return {
      desk,
      size: horizontal ? frame.offsetWidth : frame.offsetHeight,
      min: horizontal ? 300 : 280,
      max: horizontal
        ? desk.clientWidth - 300
        : Math.max(520, window.innerHeight - 140),
    };
  }
  useLayoutEffect(() => {
    const handle = divider.current!;
    const update = () => {
      if (!handle.offsetWidth) return;
      const { size, min, max } = measure(handle);
      setPercent(
        Math.min(
          100,
          Math.max(0, Math.round((100 * (size - min)) / (max - min))),
        ),
      );
    };
    const observer = new ResizeObserver(update);
    observer.observe(handle.closest<HTMLElement>(".trade-layout")!);
    observer.observe(handle.parentElement!);
    update();
    return () => observer.disconnect();
  }, [axis]);
  function resize(handle: HTMLElement, value: number | null) {
    const { desk, min, max } = measure(handle);
    if (value === null) {
      desk.style.removeProperty(property);
      return;
    }
    const size = Math.round(Math.max(min, Math.min(max, value)));
    desk.style.setProperty(property, size + "px");
  }
  const name = horizontal ? "Market panel width" : "Market panel height";
  return (
    <div
      ref={divider}
      className={"desk-divider resize-" + axis}
      role="separator"
      aria-orientation={horizontal ? "vertical" : "horizontal"}
      aria-label={name}
      aria-controls="trade-market"
      aria-valuenow={percent}
      tabIndex={0}
      title={name + " · Drag to resize, double-click to reset"}
      onDoubleClick={(e) => resize(e.currentTarget, null)}
      onPointerDown={(e) => {
        if (e.button !== 0) return;
        e.preventDefault();
        e.currentTarget.focus();
        start.current = {
          pointer: horizontal ? e.clientX : e.clientY,
          size: measure(e.currentTarget).size,
        };
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId))
          resize(
            e.currentTarget,
            start.current.size +
              (horizontal ? e.clientX : e.clientY) -
              start.current.pointer,
          );
      }}
      onKeyDown={(e) => {
        const bounds = measure(e.currentTarget);
        const less = horizontal ? "ArrowLeft" : "ArrowUp",
          more = horizontal ? "ArrowRight" : "ArrowDown";
        if (![less, more, "Home", "End", "Enter"].includes(e.key)) return;
        e.preventDefault();
        resize(
          e.currentTarget,
          e.key === "Enter"
            ? null
            : e.key === "Home"
              ? bounds.min
              : e.key === "End"
                ? bounds.max
                : bounds.size + (e.key === less ? -24 : 24),
        );
      }}
    >
      <i aria-hidden="true" />
    </div>
  );
}
