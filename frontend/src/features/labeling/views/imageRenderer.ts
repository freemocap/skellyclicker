/** WebGL2 frame renderer (04 §Rendering stack): one textured quad placed by the view
 * transform, plus display-only adjustments in the fragment shader. Adjustments never touch
 * stored data or exports. */
import type {ViewTransform} from './coords';

export interface Adjustments {
  /** Added to each channel, -1..1. */
  brightness: number;
  /** Contrast factor around 0.5; 1 = unchanged. */
  contrast: number;
  /** Display gamma; 1 = unchanged. */
  gamma: number;
  invert: boolean;
}

export const NO_ADJUSTMENTS: Adjustments = {brightness: 0, contrast: 1, gamma: 1, invert: false};

export function isAdjusted(a: Adjustments): boolean {
  return a.brightness !== 0 || a.contrast !== 1 || a.gamma !== 1 || a.invert;
}

const VERTEX = `#version 300 es
in vec2 a_corner;            // 0..1 quad corner
uniform vec2 u_texSize;      // texture px
uniform vec3 u_transform;    // s, tx, ty (CSS px)
uniform vec2 u_viewSize;     // CSS px
out vec2 v_uv;
void main() {
  vec2 view = a_corner * u_texSize * u_transform.x + u_transform.yz;
  vec2 clip = view / u_viewSize * 2.0 - 1.0;
  gl_Position = vec4(clip.x, -clip.y, 0.0, 1.0);
  v_uv = a_corner;
}`;

const FRAGMENT = `#version 300 es
precision highp float;
in vec2 v_uv;
uniform sampler2D u_image;
uniform float u_brightness;
uniform float u_contrast;
uniform float u_gamma;
uniform bool u_invert;
out vec4 color;
void main() {
  vec3 c = texture(u_image, v_uv).rgb;
  if (u_invert) c = 1.0 - c;
  c = c + u_brightness;
  c = (c - 0.5) * u_contrast + 0.5;
  c = pow(clamp(c, 0.0, 1.0), vec3(1.0 / u_gamma));
  color = vec4(c, 1.0);
}`;

function compile(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader {
  const shader = gl.createShader(type)!;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    throw new Error(`shader compile failed: ${gl.getShaderInfoLog(shader)}`);
  }
  return shader;
}

export class ImageRenderer {
  private readonly gl: WebGL2RenderingContext;
  private readonly program: WebGLProgram;
  private readonly texture: WebGLTexture;
  private readonly uniforms: Record<string, WebGLUniformLocation | null>;
  private texSize: [number, number] | null = null;

  constructor(private readonly canvas: HTMLCanvasElement) {
    const gl = canvas.getContext('webgl2', {antialias: false, premultipliedAlpha: false, preserveDrawingBuffer: false});
    if (!gl) throw new Error('WebGL2 is not available');
    this.gl = gl;
    const program = gl.createProgram()!;
    gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX));
    gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(`link failed: ${gl.getProgramInfoLog(program)}`);
    this.program = program;
    gl.useProgram(program);

    const corners = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, corners);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([0, 0, 1, 0, 0, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, 'a_corner');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    this.texture = gl.createTexture()!;
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_COLORSPACE_CONVERSION_WEBGL, gl.NONE);

    this.uniforms = Object.fromEntries(
      ['u_texSize', 'u_transform', 'u_viewSize', 'u_image', 'u_brightness', 'u_contrast', 'u_gamma', 'u_invert'].map((n) => [
        n,
        gl.getUniformLocation(program, n),
      ]),
    );
  }

  /** Upload a frame. The texture object is reused. */
  setImage(image: ImageBitmap): void {
    const gl = this.gl;
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, image);
    this.texSize = [image.width, image.height];
  }

  clearImage(): void {
    this.texSize = null;
  }

  /** Draw at CSS size `viewWidth × viewHeight` with device pixel ratio `dpr`. Pixels are shown
   * nearest-neighbour from 1:1 up (individual pixels visible), linear below. */
  draw(t: ViewTransform, viewWidth: number, viewHeight: number, dpr: number, adjustments: Adjustments, smooth?: boolean): void {
    const gl = this.gl;
    const width = Math.max(1, Math.round(viewWidth * dpr));
    const height = Math.max(1, Math.round(viewHeight * dpr));
    if (this.canvas.width !== width || this.canvas.height !== height) {
      this.canvas.width = width;
      this.canvas.height = height;
    }
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT);
    if (!this.texSize) return;
    const filter = (smooth ?? t.s < 1) ? gl.LINEAR : gl.NEAREST;
    gl.bindTexture(gl.TEXTURE_2D, this.texture);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, filter);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, filter);
    const u = this.uniforms;
    gl.uniform2f(u.u_texSize!, this.texSize[0], this.texSize[1]);
    gl.uniform3f(u.u_transform!, t.s, t.tx, t.ty);
    gl.uniform2f(u.u_viewSize!, viewWidth, viewHeight);
    gl.uniform1i(u.u_image!, 0);
    gl.uniform1f(u.u_brightness!, adjustments.brightness);
    gl.uniform1f(u.u_contrast!, adjustments.contrast);
    gl.uniform1f(u.u_gamma!, adjustments.gamma);
    gl.uniform1i(u.u_invert!, adjustments.invert ? 1 : 0);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
  }

  dispose(): void {
    this.gl.deleteTexture(this.texture);
    this.gl.deleteProgram(this.program);
  }
}
