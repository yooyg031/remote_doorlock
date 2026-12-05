# vendor — three.js 번들

`three-rdl.min.js`는 3D 도어 모형(`twin3d.js`)에 필요한 three.js r187 클래스와 OrbitControls만 묶은 ES 모듈이다. 인터넷이 없는 시연장에서도 동작하도록 저장소에 포함한다 (약 0.55 MB).

## 재생성

```bash
mkdir /tmp/b3 && cd /tmp/b3 && npm init -y && npm i three@0.187.0 esbuild
# 아래 entry.js 작성 후
npx esbuild entry.js --bundle --format=esm --minify --legal-comments=none > three-rdl.min.js  # 맨 앞 라이선스 주석은 직접 붙인다
```

```js
export { Scene, PerspectiveCamera, WebGLRenderer, HemisphereLight, DirectionalLight, AmbientLight, Group, Mesh,
  BoxGeometry, CylinderGeometry, SphereGeometry, CapsuleGeometry, PlaneGeometry, CircleGeometry, TorusGeometry,
  MeshStandardMaterial, MeshBasicMaterial, Color, Vector3, MathUtils, SRGBColorSpace, ACESFilmicToneMapping,
  PCFSoftShadowMap, RingGeometry, DoubleSide, ShadowMaterial } from 'three';
export { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
```

## 라이선스 (three.js, MIT)

```
The MIT License

Copyright © 2010-2026 three.js authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```
