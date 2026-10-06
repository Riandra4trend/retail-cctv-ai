/**
 * Constants and coordinate conventions from `contracts/cctv_contracts/geometry.py`.
 * The algorithms are ported in `lib/geometry.ts` and `lib/homography.ts`.
 *
 * - Image space: normalized [0, 1], x to the right, y DOWN.
 * - Floor space: metres from the plan's top-left corner, x right, y down.
 * - Homography: 3x3, normalized image -> floor metres; projected points with w <= 0 are invalid.
 * - Line sides: "left"/"right" as seen on screen when walking from point A to point B.
 */

/** `[x, y]` */
export type Point = [number, number];

export const MAX_POLYGON_POINTS = 64;
/** 0.01 % of the frame. */
export const MIN_POLYGON_AREA = 1e-4;
/** Privacy masks use a smaller minimum area (`CameraConfig._masks`). */
export const MIN_MASK_AREA = 1e-5;
export const MAX_PRIVACY_MASKS = 32;
export const MIN_LINE_LENGTH = 0.02;

export type LineSide = 'left' | 'right';
