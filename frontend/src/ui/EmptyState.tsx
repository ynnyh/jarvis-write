// EmptyState — 统一空态容器(虚线框居中),替代各处手写的「card muted」空提示。
// 按场景提供三套轻插画:book(默认,书页 + 金色故事线)、film(制片场记板)、spark(灵感/台账星芒);
// 全部纯装饰 SVG、颜色走 CSS 令牌,暗色主题自动跟随且无 viewBox 裁切。
export type EmptyVariant = "book" | "film" | "spark";

function EmptyArt({ variant }: { variant: EmptyVariant }) {
  if (variant === "film") {
    return (
      <svg className="empty-ico" viewBox="0 0 72 48" aria-hidden="true">
        {/* 场记板上板 */}
        <path d="M8 15 L58 11 L60 29 L10 33 Z"
          fill="var(--brand-weak)" stroke="var(--brand)" strokeWidth="2" strokeLinejoin="round" />
        <path d="M14 20 L54 16.8" stroke="var(--brand)" strokeWidth="1.6" strokeLinecap="round" />
        <path d="M15 25 L55 21.8" stroke="var(--brand)" strokeWidth="1.6" strokeLinecap="round" />
        {/* 下板 */}
        <path d="M18 37.5 L54 34.5 L56 40.5 L20 43.5 Z"
          fill="var(--surface)" stroke="var(--brand)" strokeWidth="2" strokeLinejoin="round" />
        {/* 右上四芒星:全点收在 x<=69 内,不再超出 72 裁切 */}
        <path d="M64 7 L65.3 10.7 L69 12 L65.3 13.3 L64 17 L62.7 13.3 L59 12 L62.7 10.7 Z"
          fill="var(--gold)" />
      </svg>
    );
  }
  if (variant === "spark") {
    return (
      <svg className="empty-ico" viewBox="0 0 72 48" aria-hidden="true">
        {/* 故事线弧 + 三枚星点:契合灵感/母题/台账场景 */}
        <path d="M12 36 C 24 34, 30 18, 56 13"
          fill="none" stroke="var(--gold)" strokeWidth="2.2" strokeLinecap="round" />
        <circle cx="14" cy="35.5" r="3.2" fill="var(--brand-weak)" stroke="var(--brand)" strokeWidth="1.8" />
        <circle cx="34" cy="24" r="3.6" fill="var(--surface)" stroke="var(--brand)" strokeWidth="1.8" />
        <path d="M56 6 L57.6 10.4 L62 12 L57.6 13.6 L56 18 L54.4 13.6 L50 12 L54.4 10.4 Z"
          fill="var(--gold)" />
      </svg>
    );
  }
  return (
    <svg className="empty-ico" viewBox="0 0 72 48" aria-hidden="true">
      {/* 摊开的宣纸书页:左页浅墨青底,右页宣纸底,底端一笔旧金故事线呼应 BrandMark */}
      <path d="M11 12 C 20 10, 29 11, 36 15 L36 39 C 29 35, 20 34, 11 36 Z"
        fill="var(--brand-weak)" stroke="var(--brand)" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M61 12 C 52 10, 43 11, 36 15 L36 39 C 43 35, 52 34, 61 36 Z"
        fill="var(--surface)" stroke="var(--brand)" strokeWidth="1.8" strokeLinejoin="round" />
      <path d="M16 19 H29 M16 24 H27 M16 29 H24" stroke="var(--brand)" strokeWidth="1.4" strokeLinecap="round" opacity="0.55" />
      <path d="M43 19 H55 M43 24 H53" stroke="var(--brand)" strokeWidth="1.4" strokeLinecap="round" opacity="0.45" />
      <path d="M42 31 C 48 29, 53 26, 59 19" fill="none" stroke="var(--gold)" strokeWidth="2.2" strokeLinecap="round" />
      <circle cx="59" cy="19" r="2.3" fill="var(--gold)" />
    </svg>
  );
}

export default function EmptyState({
  children,
  variant = "book",
}: {
  children: React.ReactNode;
  variant?: EmptyVariant;
}) {
  return (
    <div className="empty-state">
      <EmptyArt variant={variant} />
      <div>{children}</div>
    </div>
  );
}
