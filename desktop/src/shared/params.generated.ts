// Generated from schema/params.schema.json by scripts/gen-schema.mjs.
export const PARAMETERS = {
  "filmStock": {
    "wire": "film_stock",
    "path": "film.info.stock",
    "layer": "shoot",
    "default": "kodak_portra_400",
    "catalog": "films"
  },
  "printStock": {
    "wire": "print_stock",
    "path": "print.info.stock",
    "layer": "print",
    "default": "kodak_portra_endura",
    "catalog": "papers"
  },
  "lensBlurUm": {
    "wire": "lens_blur_um",
    "path": "camera.lens_blur_um",
    "layer": "shoot",
    "default": 0,
    "range": [
      0,
      200
    ]
  },
  "densityCurveGamma": {
    "wire": "density_curve_gamma",
    "path": "film_render.density_curve_gamma",
    "layer": "shoot",
    "default": 1,
    "range": [
      0.2,
      4
    ]
  },
  "scannerLensBlur": {
    "wire": "scanner_lens_blur",
    "path": "scanner.lens_blur",
    "layer": "print",
    "default": 0,
    "range": [
      0,
      20
    ]
  },
  "cameraSsfProfile": {
    "wire": "camera_ssf_profile",
    "path": "camera.ssf_profile",
    "layer": "shoot",
    "default": "off"
  },
  "scannerModel": {
    "wire": "scanner_model",
    "path": "scanner.model",
    "layer": "print",
    "default": "off"
  },
  "scannerAmount": {
    "wire": "scanner_amount",
    "path": "scanner.amount",
    "layer": "print",
    "default": 1,
    "range": [
      0,
      1
    ]
  }
} as const;
export const CAMERA_SSF_PROFILES = [
  "off",
  "auto",
  "sony_a7m4",
  "sony_a7r2",
  "canon_5d_mk2",
  "canon_r5",
  "nikon_d810",
  "nikon_z7",
  "fujifilm_xt4",
  "leica_m11",
  "panasonic_s1h",
  "arri_alexa"
] as const;
export const SCANNER_MODELS = [
  "off",
  "noritsu_hs1800",
  "frontier_sp3000"
] as const;
export const LOCAL_MASK_KINDS = [
  "linear",
  "radial",
  "subject",
  "brush"
] as const;
export const OUTPUT_FORMATS = [
  "jpeg",
  "png",
  "png16",
  "tiff8",
  "tiff16",
  "webp",
  "avif",
  "jxl",
  "exr"
] as const;
export const TARGET_COLOR_SPACES = [
  {
    "value": "sRGB",
    "label": "sRGB"
  },
  {
    "value": "display-p3",
    "label": "Display P3"
  },
  {
    "value": "prophoto",
    "label": "ProPhoto RGB"
  },
  {
    "value": "adobe-rgb",
    "label": "Adobe RGB (1998)"
  },
  {
    "value": "rec2020",
    "label": "Rec.2020"
  }
] as const;
export const CLIPBOARD_GROUPS = [
  "filmAndPaper",
  "development",
  "exposure",
  "whiteBalance",
  "filmEffects",
  "printEffects",
  "scannerAndMask",
  "scenePlacement",
  "postGrade",
  "localMasks",
  "printDodgeBurn",
  "geometry",
  "framing"
] as const;
export const GROUP_PATHS = {
  "filmAndPaper": [
    "params.filmStock",
    "params.printStock",
    "params.scanFilm",
    "params.digitalIntermediate",
    "params.extendedDynamicRange"
  ],
  "development": [
    "params.development"
  ],
  "exposure": [
    "params.autoExposure",
    "params.autoExposureMethod",
    "params.exposureCompensationEV",
    "params.exposureBaselineEV",
    "params.printBrightnessStops"
  ],
  "whiteBalance": [
    "decode.whiteBalance",
    "decode.temperature",
    "decode.tint",
    "params.yFilterShift",
    "params.mFilterShift"
  ],
  "filmEffects": [
    "params.filmFormatMM",
    "params.filmFrame",
    "params.filmSide",
    "params.sideLengthMM",
    "params.grainActive",
    "params.halationActive",
    "params.glareActive",
    "params.effects"
  ],
  "printEffects": [
    "params.printEffects",
    "params.preflashExposure"
  ],
  "scannerAndMask": [
    "params.scannerModel",
    "params.scannerAmount",
    "params.scannerWhiteCorrection",
    "params.scannerBlackCorrection",
    "params.scannerLensBlur",
    "params.scanUnsharpSigma",
    "params.scanUnsharpAmount",
    "params.contrastMask",
    "params.enlargerLensBlur",
    "params.enlargerDichroics",
    "params.enlargerCallierQ",
    "params.paperSurface",
    "params.printGrainAmount",
    "params.bwSilverTone",
    "params.scanIlluminant",
    "params.viewingIlluminant",
    "params.cameraFilter",
    "params.cameraSsfProfile",
    "params.fujiFourthLayer",
    "params.grainModel",
    "params.halationBaseMaterial",
    "params.glareModel",
    "params.diffusionFilter",
    "params.lensCharacter",
    "params.decodeCurve",
    "params.decodeCurveText"
  ],
  "scenePlacement": [
    "params.sceneLatitude",
    "placementNeedsFit"
  ],
  "postGrade": [
    "adjustments.enabled",
    "adjustments.temperature",
    "adjustments.tint",
    "adjustments.exposure",
    "adjustments.contrast",
    "adjustments.brightness",
    "adjustments.saturation",
    "adjustments.highlights",
    "adjustments.shadows",
    "adjustments.blackPoint",
    "adjustments.whitePoint",
    "adjustments.hsl",
    "adjustments.lookLut",
    "adjustments.curves",
    "adjustments.colorBalance",
    "adjustments.vignette"
  ],
  "localMasks": [
    "adjustments.local"
  ],
  "printDodgeBurn": [
    "adjustments.dodgeBurn"
  ],
  "geometry": [
    "geometry"
  ],
  "framing": [
    "params.filmEdge",
    "params.dateBack",
    "params.overscanCarrier",
    "border",
    "instant"
  ]
} as const;
export const DEFAULT_CLIPBOARD_GROUPS = [
  "filmAndPaper",
  "development",
  "exposure",
  "whiteBalance",
  "filmEffects",
  "printEffects",
  "scannerAndMask",
  "scenePlacement",
  "postGrade"
] as const;
export const LAYER2_DEFAULTS = {
  "enabled": true,
  "temperature": 0,
  "tint": 0,
  "exposure": 0,
  "contrast": 0,
  "brightness": 0,
  "saturation": 0,
  "highlights": 0,
  "shadows": 0,
  "blackPoint": 0,
  "whitePoint": 0
} as const;
export const LAYER2_RANGES = {
  "temperature": [
    -100,
    100
  ],
  "tint": [
    -100,
    100
  ],
  "exposure": [
    -3,
    3
  ],
  "contrast": [
    -50,
    50
  ],
  "brightness": [
    -50,
    50
  ],
  "saturation": [
    -100,
    100
  ],
  "highlights": [
    -100,
    100
  ],
  "shadows": [
    -100,
    100
  ],
  "blackPoint": [
    0,
    50
  ],
  "whitePoint": [
    0,
    50
  ]
} as const;
