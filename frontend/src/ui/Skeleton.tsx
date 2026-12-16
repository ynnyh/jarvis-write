// 统一骨架屏组件:替代路由切换和公开分享页的裸「加载中…」文字,减少布局抖动。
// 动画与令牌走 02-base.css(.skel-line / .skel-card),遵循 prefers-reduced-motion。

export function PageSkeleton({ label = "加载中…" }: { label?: string }) {
  return (
    <div className="skel-page" role="status" aria-live="polite">
      <div className="skel-head">
        <div className="skel-line skel-title" />
        <div className="skel-line skel-pill" />
      </div>
      <div className="skel-card">
        <div className="skel-line skel-w70" />
        <div className="skel-line skel-w90" />
        <div className="skel-line skel-w55" />
      </div>
      <div className="skel-card">
        <div className="skel-line skel-w45" />
        <div className="skel-line skel-w85" />
      </div>
      <span className="skel-caption">{label}</span>
    </div>
  );
}

export function ArticleSkeleton({ label = "加载中…" }: { label?: string }) {
  return (
    <div className="skel-article" role="status" aria-live="polite">
      <div className="skel-line skel-title" />
      <div className="skel-line skel-w45" />
      <div className="skel-gap" />
      <div className="skel-line skel-w95" />
      <div className="skel-line skel-w90" />
      <div className="skel-line skel-w85" />
      <div className="skel-line skel-w70" />
      <span className="skel-caption">{label}</span>
    </div>
  );
}
