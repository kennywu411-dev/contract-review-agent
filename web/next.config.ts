import type { NextConfig } from "next";

// 在线演示部署在 /<仓库名> 子路径下（GitHub Pages），由 NEXT_PUBLIC_BASE_PATH 指定；本地托管时为空
const basePath = process.env.NEXT_PUBLIC_BASE_PATH || undefined;

const nextConfig: NextConfig = {
  output: "export", // 静态导出到 web/out，由 `cra serve`（FastAPI）托管，一条命令启动
  basePath,
  devIndicators: false,
  images: { unoptimized: true },
  trailingSlash: true, // 导出成 eval/index.html，FastAPI 静态托管能直接按目录找到
};

export default nextConfig;
