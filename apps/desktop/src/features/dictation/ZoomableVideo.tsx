/** 可缩放视频：默认完整适配（object-fit contain + 按视频原始宽高比定容器，不裁切）；
 * 悬停滚轮缩放（0.5x~3x，以鼠标为中心）、放大后拖拽平移（钳制边界）、双击复位。 */

import {
  useEffect,
  useRef,
  useState,
  type Ref,
  type SyntheticEvent,
} from "react";

interface ZoomableVideoProps {
  src: string;
  heightClass: string;
  videoRef: Ref<HTMLVideoElement>;
  onTimeUpdate: (e: SyntheticEvent<HTMLVideoElement>) => void;
  /** 双击复位时也触发（用于父组件同步播放/暂停等，可选） */
  onVideoClick?: () => void;
  /** 视频加载失败回调（可选，父组件据此提示用户） */
  onError?: () => void;
}

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 3;

/** 把平移量钳制在「内容始终覆盖容器」的范围内（transform-origin: 0 0）。 */
function clampOffset(
  offset: { x: number; y: number },
  zoom: number,
  containerW: number,
  containerH: number
): { x: number; y: number } {
  if (zoom <= 1) return { x: 0, y: 0 };
  return {
    x: Math.min(0, Math.max(-(zoom - 1) * containerW, offset.x)),
    y: Math.min(0, Math.max(-(zoom - 1) * containerH, offset.y)),
  };
}

export function ZoomableVideo({
  src,
  heightClass,
  videoRef,
  onTimeUpdate,
  onVideoClick,
  onError,
}: ZoomableVideoProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const [offset, setOffset] = useState({ x: 0, y: 0 });
  // 视频原始宽高比（loadedmetadata 后更新；未知前 16:9）
  const [aspect, setAspect] = useState<number>(16 / 9);
  const dragRef = useRef<{ x: number; y: number; ox: number; oy: number } | null>(null);

  /** 钳制到当前容器尺寸。 */
  const clamp = (off: { x: number; y: number }, z: number) => {
    const el = containerRef.current;
    if (!el) return off;
    return clampOffset(off, z, el.clientWidth, el.clientHeight);
  };

  // 滚轮缩放（原生监听：需要 passive:false 才能 preventDefault 阻止页面滚动）
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      setZoom((prevZoom) => {
        const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
        const next = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, prevZoom * factor));
        // 以鼠标位置为缩放中心：保持鼠标下的点不动
        setOffset((prev) =>
          clamp(
            {
              x: px - (px - prev.x) * (next / prevZoom),
              y: py - (py - prev.y) * (next / prevZoom),
            },
            next
          )
        );
        return next;
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, []);

  // 拖拽平移（zoom > 1 时）
  const onMouseDown = (e: React.MouseEvent) => {
    if (zoom <= 1) return;
    dragRef.current = { x: e.clientX, y: e.clientY, ox: offset.x, oy: offset.y };
  };
  const onMouseMove = (e: React.MouseEvent) => {
    const d = dragRef.current;
    if (!d) return;
    setOffset(clamp({ x: d.ox + (e.clientX - d.x), y: d.oy + (e.clientY - d.y) }, zoom));
  };
  const endDrag = () => {
    dragRef.current = null;
  };

  /** 双击：复位缩放与平移（回到完整适配）。 */
  const reset = () => {
    setZoom(1);
    setOffset({ x: 0, y: 0 });
  };

  return (
    <div
      ref={containerRef}
      className={`${heightClass} relative mx-auto w-full overflow-hidden rounded-lg bg-black select-none`}
      // 按视频原始宽高比定容器（完整适配，不裁切；高度上限由 heightClass 约束，
      // 超出时 object-fit: contain 在两侧/上下留黑边）
      style={{ cursor: zoom > 1 ? "grab" : "default", aspectRatio: `${aspect}` }}
      onMouseDown={onMouseDown}
      onMouseMove={onMouseMove}
      onMouseUp={endDrag}
      onMouseLeave={endDrag}
      onDoubleClick={(e) => {
        e.preventDefault();
        reset();
      }}
      title="滚轮缩放 · 放大后拖拽平移 · 双击复位"
    >
      <video
        ref={videoRef}
        src={src}
        className="h-full w-full"
        style={{
          objectFit: "contain", // 默认完整适配：不裁切，留黑边
          transform: `translate(${offset.x}px, ${offset.y}px) scale(${zoom})`,
          transformOrigin: "0 0",
        }}
        onLoadedMetadata={(e) => {
          const v = e.currentTarget;
          if (v.videoWidth && v.videoHeight) setAspect(v.videoWidth / v.videoHeight);
        }}
        onTimeUpdate={onTimeUpdate}
        onError={onError}
        onClick={onVideoClick}
      />
      {zoom !== 1 && (
        <span className="absolute right-2 top-2 rounded bg-black/60 px-1.5 py-0.5 text-xs text-white">
          {zoom.toFixed(1)}x
        </span>
      )}
    </div>
  );
}
