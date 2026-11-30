# jsQR (vendorizado)

- Paquete: `jsqr` 1.4.0 (npm), archivo `dist/jsQR.js` sin cambios.
- Origen: https://registry.npmjs.org/jsqr/-/jsqr-1.4.0.tgz
- Integridad del tarball (verificada contra el registro de npm):
  `sha512-dxLob7q65Xg2DvstYkRpkYtmKm2sPJ9oFhrhmudT1dZvNFFTlroai3AWSpLey/w5vMcLBXRgOJsbXpdN9HzU/A==`
- Licencia: Apache-2.0 (ver `LICENSE` en esta carpeta).
- Proyecto: https://github.com/cozmo/jsQR

Se usa en la página del convenio (`/convenio/`, issue #11) para leer el QR del
ticket desde la cámara del celular. Se carga como script global (`window.jsQR`),
no pasa por webpack.
