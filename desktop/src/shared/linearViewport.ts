import type { DisplaySpace } from './protocol';

export interface LinearSize {
  readonly width: number;
  readonly height: number;
}

export interface LinearPreviewInput extends LinearSize {
  readonly pixels: Uint8Array;
  readonly geometry: ReadonlyArray<LinearSize & {
    readonly parameters: readonly number[];
    readonly turns: number;
    readonly flips: number;
    readonly resize_filter?: 'mitchell';
  }>;
  readonly local?: {
    readonly count: number;
    readonly layers: Uint8Array;
    readonly masks: Uint8Array;
  };
  readonly target: {
    readonly display: DisplaySpace;
    readonly matrix: readonly number[];
    readonly toXyz: readonly number[];
    readonly toRgb: readonly number[];
    readonly constants: readonly number[];
    readonly rows: number;
    readonly columns: number;
    readonly lightness: boolean;
    readonly cmax: Uint8Array;
  };
}
