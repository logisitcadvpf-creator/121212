// webpack.config.mjs - reload trigger
import path from "node:path";
import { fileURLToPath } from "node:url";
import { globSync } from "glob";
import webpack from "webpack";
import MiniCssExtractPlugin from "mini-css-extract-plugin";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const isDev = process.env.NODE_ENV === 'development';

const makeEntries = () => {
  // TypeScript entries
  const jsBasePath = path.join(__dirname, "src", "js");
  const jsPattern = path.posix.join(jsBasePath.replace(/\\/g, "/"), "**/*.js");
  const jsFiles = globSync(jsPattern, { nodir: true });

  const jsEntries = jsFiles.reduce((entries, file) => {
    const relativePath = path.relative(jsBasePath, file).replace(/\\/g, "/");
    const name = relativePath.replace(/\.js$/, "");
    entries[name] = path.resolve(__dirname, file);
    return entries;
  }, {});

  // CSS entries - procesar desde src/css/ y static/assets/css/
  const processCssFiles = (basePath) => {
    const cssPattern = path.posix.join(basePath.replace(/\\/g, "/"), "**/*.css");
    const cssFiles = globSync(cssPattern, { nodir: true });

    return cssFiles.reduce((entries, file) => {
      const base = path.basename(file);

      // Ignorar archivos generados o variantes que no querés buildear
      if (base.endsWith(".min.css") || base.endsWith(".map") || base.includes("-rtl")) {
        return entries;
      }

      // Mantener subcarpetas en el nombre del entry (opcional)
      const relativePath = path
        .relative(basePath, file)
        .replace(/\\/g, "/")
        .replace(/\.css$/, ""); // p.ej: "partials/ticket" o "ticket"

      entries[relativePath] = path.resolve(__dirname, file);
      return entries;
    }, {});
  };

  // CSS desde static/assets/css (legacy)
  const cssBasePath = path.join(__dirname, "static", "assets", "css");
  const cssEntries = processCssFiles(cssBasePath);

  // CSS desde src/css (modularizado)
  const srcCssBasePath = path.join(__dirname, "src", "css");
  const srcCssEntries = processCssFiles(srcCssBasePath);

  // Si querés entrada SCSS global (Bootstrap + overrides), descomenta:
  // entries["styles/main"] = path.join(__dirname, "src", "styles", "main.scss");

  // Merge cuidando colisiones de nombre: si un mismo entry (ej:
  // "views/home/salida_hora") existe como JS y como CSS, el spread plano hacía
  // que el CSS pisara al JS y el bundle JS salía en 0 bytes (página sin script).
  // Acá los combinamos en un array [js, css] para que webpack emita AMBOS:
  // js/[name].js con el código y css/[name].min.css con los estilos.
  const merged = {};
  const addAll = (entries) => {
    for (const [name, file] of Object.entries(entries)) {
      merged[name] = name in merged ? [].concat(merged[name], file) : file;
    }
  };
  addAll(jsEntries);
  addAll(cssEntries);
  addAll(srcCssEntries);

  return merged;
};

/** @type {import('webpack').Configuration} */
export default {
  // el modo lo fijamos desde los scripts npm
  entry: makeEntries(),
  output: {
    path: path.resolve(__dirname, "static/build"),
    filename: "js/[name].js",
    chunkFilename: "js/[name].chunk.js",
    publicPath: "/static/build/",
    clean: true,
  },
  module: {
    rules: [
      {
        test: /\.css$/i,
        use: [
          MiniCssExtractPlugin.loader,
          {
            loader: "css-loader",
            options: {
              esModule: false, // 🔧 clave para evitar __WEBPACK_DEFAULT_EXPORT__
              sourceMap: process.env.NODE_ENV === "development",
              importLoaders: 0
            }
          }
        ]
      },
      // Opcional: habilitá SCSS si vas a importar Bootstrap desde SCSS
      // {
      //   test: /\.s[ac]ss$/i,
      //   use: [
      //     MiniCssExtractPlugin.loader,
      //     { loader: "css-loader", options: { esModule: false, sourceMap: true, importLoaders: 1 } },
      //     { loader: "sass-loader", options: { sourceMap: true } },
      //   ],
      //   include: path.resolve(__dirname, "src", "styles"),
      // },
      {
        test: /\.(woff2?|eot|ttf|otf|png|jpe?g|gif|svg|webp)$/i,
        type: "asset",
        parser: { dataUrlCondition: { maxSize: 8 * 1024 } },
        generator: { filename: "assets/[name][contenthash][ext]" }
      },
    ],
  },
  resolve: {
    extensions: [".js"],
    alias: {
      "@": path.resolve(__dirname, "src", "js"),
      "@css": path.resolve(__dirname, "src", "css"),
      "@legacy-css": path.resolve(__dirname, "static", "assets", "css"),
    },
  },
  optimization: {
    splitChunks: false,
    runtimeChunk: false
  },
  stats: {
    assets: true,
    modules: false,
    entrypoints: true,
    timings: true,
    errorDetails: true,
  },
  devtool: process.env.WEBPACK_DEVTOOL ?? false,
  plugins: [
    new webpack.ProvidePlugin({
      $: "jquery",
      jQuery: "jquery",
      // Popper ya viene en bootstrap.bundle.js, por eso lo desactivo:
      // Popper: "@popperjs/core",
    }),
    new MiniCssExtractPlugin({
      filename: "css/[name].min.css",
      chunkFilename: "css/[name].min.css",
    }),
  ],
  // poll: el drive M: es de red (SMB) y no emite eventos de filesystem,
  // así que el watch nativo nunca recompila. El sondeo cada 1s detecta los
  // cambios igual. aggregateTimeout agrupa ráfagas de guardados.
  watchOptions: { ignored: /node_modules/, poll: 1000, aggregateTimeout: 300 },
};
