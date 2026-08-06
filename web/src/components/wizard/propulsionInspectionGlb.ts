import type { StageKind } from "@/api/propulsionPreview";

type Vec3 = readonly [number, number, number];
type Vec4 = readonly [number, number, number, number];

type MaterialKey =
  | "ablative"
  | "airBlue"
  | "amber"
  | "blue"
  | "caseComposite"
  | "carbon"
  | "combustionAmber"
  | "copper"
  | "darkMetal"
  | "flame"
  | "glass"
  | "graphite"
  | "heatRed"
  | "hot"
  | "hybridAblative"
  | "hybridBoundaryFlame"
  | "hybridCase"
  | "hybridChar"
  | "hybridFuel"
  | "hybridFuelCutFace"
  | "hybridHardware"
  | "hybridInjector"
  | "hybridNozzleSteel"
  | "hybridOxidizerFluid"
  | "hybridOxidizerSteel"
  | "hybridPlume"
  | "hybridStructure"
  | "hybridThroat"
  | "igniterCeramic"
  | "lightMetal"
  | "nozzleSteel"
  | "oxidizerFluid"
  | "oxidizerSteel"
  | "phenolicHeat"
  | "plume"
  | "pressureGold"
  | "propellantCutFace"
  | "propellantOchre"
  | "propellantOchreDark"
  | "fuelFluid"
  | "fuelTitanium"
  | "feedFuel"
  | "feedOxidizer"
  | "injectorNickel"
  | "liquidChamberNickel"
  | "liquidCoolingCopper"
  | "liquidFuelIdentification"
  | "liquidHeatStain"
  | "liquidOxidizerIdentification"
  | "liquidThroatCeramic"
  | "rubber"
  | "shell"
  | "steel"
  | "turbofanBypassAir"
  | "turbofanCeramic"
  | "turbofanCombustor"
  | "turbofanCompressor"
  | "turbofanCoreAir"
  | "turbofanFanComposite"
  | "turbofanFanEdge"
  | "turbofanHotGas"
  | "turbofanMount"
  | "turbofanNacelle"
  | "turbofanShaft"
  | "turbofanStator"
  | "turbofanTurbine"
  | "turbojetCasing"
  | "turbojetColdFlow"
  | "turbojetCombustor"
  | "turbojetCompressor"
  | "turbojetCutEdge"
  | "turbojetExhaust"
  | "turbojetFlame"
  | "turbojetLiner"
  | "turbojetMount"
  | "turbojetShaft"
  | "turbojetStator"
  | "turbojetTailpipe"
  | "turbojetTurbine"
  | "turbojetTurbineHot"
  | "turbojetHotWall"
  | "ramjetCasing"
  | "ramjetCutEdge"
  | "ramjetCenterbody"
  | "ramjetShock"
  | "ramjetShockEdge"
  | "ramjetCompressedFlow"
  | "ramjetFuelHardware"
  | "ramjetLiner"
  | "ramjetPortEdge"
  | "ramjetFlameholder"
  | "ramjetFlameCore"
  | "ramjetFlameMid"
  | "ramjetHotGas"
  | "ramjetHeatStain"
  | "ramjetNozzleHot"
  | "ramjetNozzle"
  | "ramjetExhaust"
  | "ramjetPlumeBody"
  | "ramjetPlumeCore"
  | "ramjetExitEdge"
  | "ramjetMount"
  | "scramjetShell"
  | "scramjetCompressionSurface"
  | "scramjetCutEdge"
  | "scramjetShock"
  | "scramjetShockTrace"
  | "scramjetCompressedFlow"
  | "scramjetLiner"
  | "scramjetLinerPort"
  | "scramjetFuelRail"
  | "scramjetInjector"
  | "scramjetCavity"
  | "scramjetHotWall"
  | "scramjetFlameCore"
  | "scramjetFlameMid"
  | "scramjetHotGas"
  | "scramjetNozzle"
  | "scramjetExitEdge"
  | "scramjetExhaust"
  | "scramjetPlumeLayer"
  | "scramjetPlumeCore"
  | "scramjetMount"
  | "turbopumpNickel";

interface MaterialSpec {
  name: string;
  baseColor: Vec4;
  metallic: number;
  roughness: number;
  alphaMode?: "BLEND";
  doubleSided?: boolean;
  emissive?: Vec3;
}

interface PrimitiveBuffer {
  positions: number[];
  normals: number[];
  indices: number[];
}

interface AccessorSpec {
  bufferView: number;
  componentType: number;
  count: number;
  type: "SCALAR" | "VEC3";
  min?: number[];
  max?: number[];
}

const MATERIALS: Record<MaterialKey, MaterialSpec> = {
  oxidizerSteel: {
    name: "cold brushed nickel oxidizer pressure vessel",
    baseColor: [0.11, 0.21, 0.28, 1],
    metallic: 0.82,
    roughness: 0.33,
    doubleSided: true,
  },
  oxidizerFluid: {
    name: "restrained cyan oxidizer inspection volume",
    baseColor: [0.03, 0.35, 0.44, 0.2],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    doubleSided: true,
  },
  fuelTitanium: {
    name: "warm titanium fuel pressure vessel",
    baseColor: [0.34, 0.12, 0.035, 1],
    metallic: 0.62,
    roughness: 0.42,
    doubleSided: true,
  },
  fuelFluid: {
    name: "muted amber fuel inspection volume",
    baseColor: [0.38, 0.14, 0.025, 0.2],
    metallic: 0,
    roughness: 0.28,
    alphaMode: "BLEND",
    doubleSided: true,
  },
  feedOxidizer: {
    name: "insulated oxidizer feed circuit",
    baseColor: [0.075, 0.22, 0.27, 1],
    metallic: 0.72,
    roughness: 0.3,
    doubleSided: true,
  },
  feedFuel: {
    name: "copper-coded fuel feed circuit",
    baseColor: [0.3, 0.1, 0.025, 1],
    metallic: 0.8,
    roughness: 0.28,
    doubleSided: true,
  },
  liquidOxidizerIdentification: {
    name: "cool cyan liquid-oxygen identification sleeves",
    baseColor: [0.035, 0.42, 0.56, 1],
    metallic: 0.42,
    roughness: 0.24,
    doubleSided: true,
  },
  liquidFuelIdentification: {
    name: "warm amber fuel identification sleeves",
    baseColor: [0.62, 0.21, 0.035, 1],
    metallic: 0.58,
    roughness: 0.27,
    doubleSided: true,
  },
  turbopumpNickel: {
    name: "machined nickel turbopump package",
    baseColor: [0.16, 0.185, 0.205, 1],
    metallic: 0.94,
    roughness: 0.24,
    doubleSided: true,
  },
  injectorNickel: {
    name: "drilled nickel injector face and manifolds",
    baseColor: [0.34, 0.38, 0.41, 1],
    metallic: 0.92,
    roughness: 0.16,
    doubleSided: true,
  },
  liquidChamberNickel: {
    name: "heat-stained nickel combustion chamber jacket",
    baseColor: [0.075, 0.088, 0.108, 1],
    metallic: 0.91,
    roughness: 0.23,
    doubleSided: true,
  },
  liquidCoolingCopper: {
    name: "regenerative copper cooling channels",
    baseColor: [0.39, 0.105, 0.025, 1],
    metallic: 0.84,
    roughness: 0.29,
    doubleSided: true,
  },
  liquidHeatStain: {
    name: "violet bronze liquid-engine throat heat stain",
    baseColor: [0.19, 0.07, 0.09, 1],
    metallic: 0.79,
    roughness: 0.35,
    emissive: [0.018, 0.004, 0.006],
    doubleSided: true,
  },
  liquidThroatCeramic: {
    name: "dark ceramic liquid-engine throat insert",
    baseColor: [0.018, 0.014, 0.013, 1],
    metallic: 0.03,
    roughness: 0.86,
    doubleSided: true,
  },
  hybridCase: {
    name: "sectioned hybrid motor filament-wound pressure case",
    baseColor: [0.052, 0.071, 0.088, 1],
    metallic: 0.62,
    roughness: 0.32,
    doubleSided: true,
  },
  hybridOxidizerSteel: {
    name: "brushed nickel hybrid oxidizer pressure vessel",
    baseColor: [0.13, 0.175, 0.205, 1],
    metallic: 0.9,
    roughness: 0.3,
    doubleSided: true,
  },
  hybridOxidizerFluid: {
    name: "restrained cyan hybrid oxidizer inspection volume",
    baseColor: [0.025, 0.28, 0.35, 0.17],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    doubleSided: true,
  },
  hybridHardware: {
    name: "machined hybrid feed valve and regulator hardware",
    baseColor: [0.145, 0.17, 0.19, 1],
    metallic: 0.94,
    roughness: 0.22,
    doubleSided: true,
  },
  hybridStructure: {
    name: "gunmetal hybrid test-stand saddles and thrust frame",
    baseColor: [0.1, 0.125, 0.15, 1],
    metallic: 0.82,
    roughness: 0.31,
    doubleSided: true,
  },
  hybridFuel: {
    name: "segmented muted HTPB hybrid fuel grain",
    baseColor: [0.19, 0.082, 0.025, 1],
    metallic: 0,
    roughness: 0.91,
    doubleSided: true,
  },
  hybridFuelCutFace: {
    name: "sectioned five-lobed hybrid fuel port face",
    baseColor: [0.31, 0.135, 0.04, 1],
    metallic: 0,
    roughness: 0.76,
    doubleSided: true,
  },
  hybridChar: {
    name: "charred hybrid fuel regression and pyrolysis layer",
    baseColor: [0.016, 0.011, 0.009, 1],
    metallic: 0,
    roughness: 0.98,
    doubleSided: true,
  },
  hybridBoundaryFlame: {
    name: "thin port-wall hybrid boundary-layer flame",
    baseColor: [0.76, 0.18, 0.012, 0.46],
    metallic: 0,
    roughness: 0.36,
    alphaMode: "BLEND",
    emissive: [0.19, 0.024, 0],
    doubleSided: true,
  },
  hybridInjector: {
    name: "bolted drilled hybrid oxidizer injector head",
    baseColor: [0.155, 0.175, 0.185, 1],
    metallic: 0.93,
    roughness: 0.23,
    doubleSided: true,
  },
  hybridThroat: {
    name: "hybrid motor graphite throat insert",
    baseColor: [0.012, 0.014, 0.017, 1],
    metallic: 0.05,
    roughness: 0.9,
    doubleSided: true,
  },
  hybridAblative: {
    name: "sectioned hybrid nozzle phenolic ablative liner",
    baseColor: [0.17, 0.058, 0.025, 1],
    metallic: 0,
    roughness: 0.76,
    doubleSided: true,
  },
  hybridNozzleSteel: {
    name: "satin heat-treated hybrid nozzle structural shell",
    baseColor: [0.095, 0.125, 0.155, 1],
    metallic: 0.91,
    roughness: 0.21,
    doubleSided: true,
  },
  hybridPlume: {
    name: "soft hybrid exhaust plume beginning at exit plane",
    baseColor: [0.72, 0.15, 0.018, 0.2],
    metallic: 0,
    roughness: 0.16,
    alphaMode: "BLEND",
    emissive: [0.22, 0.035, 0.002],
    doubleSided: true,
  },
  turbofanNacelle: {
    name: "sectioned brushed titanium turbofan nacelle and bypass duct",
    baseColor: [0.018, 0.035, 0.085, 1],
    metallic: 0.93,
    roughness: 0.25,
    doubleSided: true,
  },
  turbofanFanComposite: {
    name: "wide-chord swept carbon-titanium fan blades",
    baseColor: [0.065, 0.095, 0.125, 1],
    metallic: 0.62,
    roughness: 0.31,
    doubleSided: true,
  },
  turbofanFanEdge: {
    name: "polished titanium fan leading edges and retention hardware",
    baseColor: [0.6, 0.69, 0.79, 1],
    metallic: 0.97,
    roughness: 0.16,
    doubleSided: true,
  },
  turbofanCompressor: {
    name: "progressive titanium booster and high-pressure compressor",
    baseColor: [0.3, 0.4, 0.5, 1],
    metallic: 0.95,
    roughness: 0.2,
    doubleSided: true,
  },
  turbofanStator: {
    name: "nickel variable stators and outlet guide vanes",
    baseColor: [0.055, 0.085, 0.115, 1],
    metallic: 0.93,
    roughness: 0.28,
    doubleSided: true,
  },
  turbofanCombustor: {
    name: "perforated heat-stained annular combustor hardware",
    baseColor: [0.12, 0.045, 0.028, 1],
    metallic: 0.83,
    roughness: 0.34,
    doubleSided: true,
  },
  turbofanCeramic: {
    name: "sectioned ceramic combustor liner and dilution ports",
    baseColor: [0.155, 0.075, 0.035, 1],
    metallic: 0.08,
    roughness: 0.78,
    doubleSided: true,
  },
  turbofanTurbine: {
    name: "heat-stained nickel high and low pressure turbine stages",
    baseColor: [0.205, 0.06, 0.085, 1],
    metallic: 0.88,
    roughness: 0.3,
    doubleSided: true,
  },
  turbofanShaft: {
    name: "concentric machined two-spool shaft and bearing system",
    baseColor: [0.055, 0.067, 0.078, 1],
    metallic: 0.96,
    roughness: 0.18,
    doubleSided: true,
  },
  turbofanMount: {
    name: "connected gunmetal turbofan maintenance cradle",
    baseColor: [0.025, 0.045, 0.065, 1],
    metallic: 0.87,
    roughness: 0.29,
    doubleSided: true,
  },
  turbofanBypassAir: {
    name: "restrained cool annular bypass airflow",
    baseColor: [0.025, 0.28, 0.38, 0.16],
    metallic: 0,
    roughness: 0.22,
    alphaMode: "BLEND",
    emissive: [0.01, 0.055, 0.085],
    doubleSided: true,
  },
  turbofanCoreAir: {
    name: "compressed cool core airflow",
    baseColor: [0.04, 0.21, 0.3, 0.18],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    emissive: [0.01, 0.035, 0.06],
    doubleSided: true,
  },
  turbofanHotGas: {
    name: "confined amber turbofan core gas path",
    baseColor: [0.56, 0.095, 0.018, 0.22],
    metallic: 0,
    roughness: 0.24,
    alphaMode: "BLEND",
    emissive: [0.12, 0.012, 0.001],
    doubleSided: true,
  },
  turbojetCasing: {
    name: "sectioned brushed titanium turbojet pressure casing",
    baseColor: [0.12, 0.175, 0.25, 1],
    metallic: 0.88,
    roughness: 0.36,
    doubleSided: true,
  },
  turbojetCutEdge: {
    name: "machined turbojet casing flanges and cut edges",
    baseColor: [0.46, 0.54, 0.64, 1],
    metallic: 0.91,
    roughness: 0.25,
    doubleSided: true,
  },
  turbojetCompressor: {
    name: "grouped swept titanium turbojet compressor rotors",
    baseColor: [0.25, 0.36, 0.49, 1],
    metallic: 0.91,
    roughness: 0.22,
    doubleSided: true,
  },
  turbojetStator: {
    name: "staggered nickel turbojet inlet and compressor stators",
    baseColor: [0.18, 0.23, 0.29, 1],
    metallic: 0.87,
    roughness: 0.34,
    doubleSided: true,
  },
  turbojetColdFlow: {
    name: "subordinate cool turbojet annulus airflow",
    baseColor: [0.025, 0.19, 0.255, 0.11],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    emissive: [0.004, 0.024, 0.035],
    doubleSided: true,
  },
  turbojetCombustor: {
    name: "dark nickel turbojet annular combustor case",
    baseColor: [0.04, 0.04, 0.045, 1],
    metallic: 0.86,
    roughness: 0.43,
    doubleSided: true,
  },
  turbojetLiner: {
    name: "perforated bronze ceramic turbojet combustor liner",
    baseColor: [0.18, 0.075, 0.025, 1],
    metallic: 0.3,
    roughness: 0.64,
    doubleSided: true,
  },
  turbojetFlame: {
    name: "localized restrained amber turbojet flame core",
    baseColor: [0.34, 0.04, 0.005, 0.07],
    metallic: 0,
    roughness: 0.4,
    alphaMode: "BLEND",
    emissive: [0.025, 0.003, 0],
    doubleSided: true,
  },
  turbojetTurbine: {
    name: "heat-stained nickel turbojet turbine rotors",
    baseColor: [0.32, 0.14, 0.055, 1],
    metallic: 0.86,
    roughness: 0.3,
    doubleSided: true,
  },
  turbojetTurbineHot: {
    name: "purple-brown heat-stained turbojet rear turbine rotor",
    baseColor: [0.2, 0.055, 0.14, 1],
    metallic: 0.84,
    roughness: 0.33,
    doubleSided: true,
  },
  turbojetShaft: {
    name: "machined concentric turbojet shaft and bearing system",
    baseColor: [0.045, 0.065, 0.1, 1],
    metallic: 0.93,
    roughness: 0.2,
    doubleSided: true,
  },
  turbojetTailpipe: {
    name: "charcoal heat-stained turbojet tailpipe and nozzle",
    baseColor: [0.035, 0.055, 0.085, 1],
    metallic: 0.87,
    roughness: 0.4,
    doubleSided: true,
  },
  turbojetHotWall: {
    name: "continuous satin nickel turbojet hot-wall liner",
    baseColor: [0.13, 0.055, 0.04, 1],
    metallic: 0.81,
    roughness: 0.42,
    doubleSided: true,
  },
  turbojetExhaust: {
    name: "restrained turbojet exhaust trace beginning at exit plane",
    baseColor: [0.42, 0.105, 0.025, 0.055],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    emissive: [0.035, 0.004, 0],
    doubleSided: true,
  },
  turbojetMount: {
    name: "connected gunmetal turbojet maintenance cradle",
    baseColor: [0.025, 0.035, 0.045, 1],
    metallic: 0.89,
    roughness: 0.32,
    doubleSided: true,
  },
  ramjetCasing: {
    name: "sectioned dark nickel ramjet cowl and pressure casing",
    baseColor: [0.038, 0.064, 0.078, 1],
    metallic: 0.91,
    roughness: 0.31,
    doubleSided: true,
  },
  ramjetCutEdge: {
    name: "machined titanium ramjet cut edges and structural flanges",
    baseColor: [0.22, 0.29, 0.32, 1],
    metallic: 0.95,
    roughness: 0.2,
    doubleSided: true,
  },
  ramjetCenterbody: {
    name: "fixed heat-resistant ramjet inlet centerbody",
    baseColor: [0.13, 0.19, 0.22, 1],
    metallic: 0.9,
    roughness: 0.27,
    doubleSided: true,
  },
  ramjetShock: {
    name: "restrained cyan inlet shock and compression surfaces",
    baseColor: [0.015, 0.28, 0.38, 0.055],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    emissive: [0.004, 0.028, 0.045],
    doubleSided: true,
  },
  ramjetShockEdge: {
    name: "crisp cyan ramjet shock intersection traces",
    baseColor: [0.02, 0.47, 0.6, 0.62],
    metallic: 0,
    roughness: 0.18,
    alphaMode: "BLEND",
    emissive: [0.012, 0.09, 0.13],
    doubleSided: true,
  },
  ramjetCompressedFlow: {
    name: "subordinate compressed ramjet diffuser airflow",
    baseColor: [0.012, 0.085, 0.115, 0.12],
    metallic: 0,
    roughness: 0.38,
    alphaMode: "BLEND",
    emissive: [0.002, 0.009, 0.013],
    doubleSided: true,
  },
  ramjetFuelHardware: {
    name: "aged bronze ramjet fuel manifold and injector struts",
    baseColor: [0.27, 0.12, 0.035, 1],
    metallic: 0.83,
    roughness: 0.3,
    doubleSided: true,
  },
  ramjetLiner: {
    name: "perforated inconel ramjet combustor liner",
    baseColor: [0.075, 0.035, 0.022, 1],
    metallic: 0.78,
    roughness: 0.5,
    doubleSided: true,
  },
  ramjetPortEdge: {
    name: "machined bronze ramjet dilution port sleeves",
    baseColor: [0.36, 0.23, 0.105, 1],
    metallic: 0.88,
    roughness: 0.27,
    doubleSided: true,
  },
  ramjetFlameholder: {
    name: "ceramic-coated ramjet vee-gutter flameholders",
    baseColor: [0.07, 0.055, 0.048, 1],
    metallic: 0.26,
    roughness: 0.76,
    doubleSided: true,
  },
  ramjetFlameCore: {
    name: "pale amber ramjet flameholding core",
    baseColor: [1, 0.74, 0.1, 0.2],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    emissive: [0.27, 0.11, 0.004],
    doubleSided: true,
  },
  ramjetFlameMid: {
    name: "restrained orange ramjet combustion mid-zone",
    baseColor: [0.95, 0.4, 0.025, 0.075],
    metallic: 0,
    roughness: 0.28,
    alphaMode: "BLEND",
    emissive: [0.1, 0.022, 0.001],
    doubleSided: true,
  },
  ramjetHotGas: {
    name: "faint contained ramjet hot-gas envelope",
    baseColor: [0.86, 0.2, 0.012, 0.018],
    metallic: 0,
    roughness: 0.4,
    alphaMode: "BLEND",
    emissive: [0.012, 0.0015, 0],
    doubleSided: true,
  },
  ramjetHeatStain: {
    name: "heat-stained ramjet transition duct and throat",
    baseColor: [0.16, 0.052, 0.035, 1],
    metallic: 0.79,
    roughness: 0.42,
    doubleSided: true,
  },
  ramjetNozzleHot: {
    name: "graded violet bronze ramjet nozzle hot-wall bands",
    baseColor: [0.22, 0.055, 0.09, 1],
    metallic: 0.82,
    roughness: 0.38,
    doubleSided: true,
  },
  ramjetNozzle: {
    name: "continuous nickel ceramic ramjet nozzle shell and liner",
    baseColor: [0.08, 0.1, 0.115, 1],
    metallic: 0.88,
    roughness: 0.34,
    doubleSided: true,
  },
  ramjetExhaust: {
    name: "faint fading ramjet exhaust envelope at exit plane",
    baseColor: [0.84, 0.22, 0.018, 0.006],
    metallic: 0,
    roughness: 0.38,
    alphaMode: "BLEND",
    emissive: [0.004, 0.0005, 0],
    doubleSided: true,
  },
  ramjetPlumeBody: {
    name: "short translucent orange ramjet exhaust body",
    baseColor: [0.94, 0.3, 0.025, 0.026],
    metallic: 0,
    roughness: 0.25,
    alphaMode: "BLEND",
    emissive: [0.028, 0.004, 0],
    doubleSided: true,
  },
  ramjetPlumeCore: {
    name: "compact pale amber ramjet exhaust core",
    baseColor: [1, 0.72, 0.2, 0.082],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    emissive: [0.09, 0.025, 0.002],
    doubleSided: true,
  },
  ramjetExitEdge: {
    name: "bright machined ramjet nozzle exit cut edge",
    baseColor: [0.52, 0.61, 0.62, 1],
    metallic: 0.97,
    roughness: 0.16,
    doubleSided: true,
  },
  ramjetMount: {
    name: "connected gunmetal ramjet inspection cradle",
    baseColor: [0.025, 0.04, 0.05, 1],
    metallic: 0.88,
    roughness: 0.34,
    doubleSided: true,
  },
  scramjetShell: {
    name: "sectioned dark nickel scramjet load-bearing shell",
    baseColor: [0.055, 0.079, 0.096, 1],
    metallic: 0.92,
    roughness: 0.3,
    doubleSided: true,
  },
  scramjetCompressionSurface: {
    name: "machined cool-steel scramjet compression ramps and cowl",
    baseColor: [0.115, 0.17, 0.2, 1],
    metallic: 0.94,
    roughness: 0.24,
    doubleSided: true,
  },
  scramjetCutEdge: {
    name: "bright titanium scramjet cut edges fasteners and hard points",
    baseColor: [0.5, 0.57, 0.58, 1],
    metallic: 0.97,
    roughness: 0.18,
    doubleSided: true,
  },
  scramjetShock: {
    name: "restrained translucent scramjet oblique-shock diagnostic sheets",
    baseColor: [0.008, 0.085, 0.11, 0.006],
    metallic: 0,
    roughness: 0.22,
    alphaMode: "BLEND",
    emissive: [0, 0.002, 0.003],
    doubleSided: true,
  },
  scramjetShockTrace: {
    name: "crisp cyan-white scramjet shock intersection traces",
    baseColor: [0.12, 0.62, 0.72, 0.62],
    metallic: 0,
    roughness: 0.18,
    alphaMode: "BLEND",
    emissive: [0.018, 0.095, 0.12],
    doubleSided: true,
  },
  scramjetCompressedFlow: {
    name: "subordinate compressed supersonic scramjet core flow",
    baseColor: [0.015, 0.09, 0.12, 0.075],
    metallic: 0,
    roughness: 0.42,
    alphaMode: "BLEND",
    emissive: [0.001, 0.006, 0.009],
    doubleSided: true,
  },
  scramjetLiner: {
    name: "ceramic-charcoal scramjet isolator and combustor liner",
    baseColor: [0.065, 0.069, 0.073, 1],
    metallic: 0.24,
    roughness: 0.79,
    doubleSided: true,
  },
  scramjetLinerPort: {
    name: "machined inconel scramjet liner cooling ports",
    baseColor: [0.35, 0.29, 0.2, 1],
    metallic: 0.82,
    roughness: 0.34,
    doubleSided: true,
  },
  scramjetFuelRail: {
    name: "aged bronze scramjet fuel manifold and distribution rails",
    baseColor: [0.28, 0.13, 0.035, 1],
    metallic: 0.86,
    roughness: 0.3,
    doubleSided: true,
  },
  scramjetInjector: {
    name: "heat-resistant inconel scramjet aerodynamic injector struts",
    baseColor: [0.17, 0.105, 0.055, 1],
    metallic: 0.9,
    roughness: 0.28,
    doubleSided: true,
  },
  scramjetCavity: {
    name: "refractory scramjet cavity flameholder and backward-facing step",
    baseColor: [0.065, 0.034, 0.026, 1],
    metallic: 0.48,
    roughness: 0.7,
    doubleSided: true,
  },
  scramjetHotWall: {
    name: "violet bronze heat-stained scramjet hot-wall panels",
    baseColor: [0.23, 0.065, 0.105, 1],
    metallic: 0.82,
    roughness: 0.4,
    doubleSided: true,
  },
  scramjetFlameCore: {
    name: "pale amber scramjet cavity-stabilized reaction core",
    baseColor: [1, 0.72, 0.12, 0.2],
    metallic: 0,
    roughness: 0.2,
    alphaMode: "BLEND",
    emissive: [0.24, 0.09, 0.003],
    doubleSided: true,
  },
  scramjetFlameMid: {
    name: "restrained orange scramjet staged-combustion streaks",
    baseColor: [0.93, 0.31, 0.025, 0.075],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    emissive: [0.08, 0.015, 0.001],
    doubleSided: true,
  },
  scramjetHotGas: {
    name: "faint contained supersonic scramjet hot-gas envelope",
    baseColor: [0.74, 0.11, 0.018, 0.022],
    metallic: 0,
    roughness: 0.42,
    alphaMode: "BLEND",
    emissive: [0.01, 0.001, 0],
    doubleSided: true,
  },
  scramjetNozzle: {
    name: "integrated asymmetric scramjet expansion-nozzle shell",
    baseColor: [0.055, 0.073, 0.086, 1],
    metallic: 0.9,
    roughness: 0.34,
    doubleSided: true,
  },
  scramjetExitEdge: {
    name: "machined titanium scramjet wide shallow afterbody exit lip",
    baseColor: [0.48, 0.55, 0.57, 1],
    metallic: 0.97,
    roughness: 0.16,
    doubleSided: true,
  },
  scramjetExhaust: {
    name: "short fading scramjet exhaust envelope at the exit plane",
    baseColor: [0.69, 0.1, 0.012, 0.003],
    metallic: 0,
    roughness: 0.4,
    alphaMode: "BLEND",
    emissive: [0.009, 0.001, 0],
    doubleSided: true,
  },
  scramjetPlumeLayer: {
    name: "continuous translucent amber scramjet plume expansion layer",
    baseColor: [0.92, 0.28, 0.018, 0.015],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    emissive: [0.026, 0.004, 0],
    doubleSided: true,
  },
  scramjetPlumeCore: {
    name: "compact pale amber scramjet exhaust core",
    baseColor: [1, 0.64, 0.1, 0.025],
    metallic: 0,
    roughness: 0.24,
    alphaMode: "BLEND",
    emissive: [0.055, 0.012, 0.001],
    doubleSided: true,
  },
  scramjetMount: {
    name: "connected gunmetal scramjet research-article cradle",
    baseColor: [0.035, 0.05, 0.06, 1],
    metallic: 0.9,
    roughness: 0.35,
    doubleSided: true,
  },
  caseComposite: {
    name: "charcoal filament-wound motor case",
    baseColor: [0.009, 0.014, 0.02, 1],
    metallic: 0.5,
    roughness: 0.34,
    doubleSided: true,
  },
  propellantOchre: {
    name: "cast ochre solid propellant grain",
    baseColor: [0.21, 0.102, 0.021, 1],
    metallic: 0,
    roughness: 0.94,
    doubleSided: true,
  },
  propellantOchreDark: {
    name: "slightly varied cast solid propellant segment",
    baseColor: [0.115, 0.043, 0.008, 1],
    metallic: 0,
    roughness: 0.91,
    doubleSided: true,
  },
  propellantCutFace: {
    name: "freshly sectioned seven-lobed propellant face",
    baseColor: [0.33, 0.16, 0.034, 1],
    metallic: 0,
    roughness: 0.72,
    doubleSided: true,
  },
  graphite: {
    name: "machined graphite throat insert",
    baseColor: [0.023, 0.026, 0.03, 1],
    metallic: 0.03,
    roughness: 0.86,
    doubleSided: true,
  },
  ablative: {
    name: "layered phenolic ablative nozzle liner",
    baseColor: [0.075, 0.026, 0.012, 1],
    metallic: 0,
    roughness: 0.8,
    doubleSided: true,
  },
  phenolicHeat: {
    name: "heat-stained phenolic throat transition",
    baseColor: [0.055, 0.009, 0.004, 1],
    metallic: 0,
    roughness: 0.74,
    doubleSided: true,
  },
  igniterCeramic: {
    name: "forward igniter ceramic and initiator",
    baseColor: [0.18, 0.105, 0.045, 1],
    metallic: 0.08,
    roughness: 0.62,
    doubleSided: true,
  },
  nozzleSteel: {
    name: "heat-treated nozzle structural shell",
    baseColor: [0.015, 0.022, 0.03, 1],
    metallic: 0.9,
    roughness: 0.18,
    doubleSided: true,
  },
  combustionAmber: {
    name: "restrained amber bore combustion",
    baseColor: [0.46, 0.045, 0.003, 0.16],
    metallic: 0,
    roughness: 0.3,
    alphaMode: "BLEND",
    emissive: [0.12, 0.008, 0],
    doubleSided: true,
  },
  airBlue: {
    name: "transparent cool intake airflow",
    baseColor: [0.04, 0.54, 1, 0.36],
    metallic: 0,
    roughness: 0.16,
    alphaMode: "BLEND",
    emissive: [0.02, 0.2, 0.7],
    doubleSided: true,
  },
  shell: {
    name: "smoked translucent sectioned casing",
    baseColor: [0.46, 0.55, 0.65, 0.085],
    metallic: 0.15,
    roughness: 0.18,
    alphaMode: "BLEND",
    doubleSided: true,
  },
  glass: {
    name: "pressure-vessel glass highlight",
    baseColor: [0.58, 0.83, 0.94, 0.18],
    metallic: 0,
    roughness: 0.06,
    alphaMode: "BLEND",
    doubleSided: true,
  },
  blue: {
    name: "oxidizer blue anodized tank",
    baseColor: [0.04, 0.52, 0.76, 0.96],
    metallic: 0.28,
    roughness: 0.2,
  },
  amber: {
    name: "warm fuel and propellant volume",
    baseColor: [0.92, 0.42, 0.1, 0.96],
    metallic: 0.12,
    roughness: 0.28,
  },
  copper: {
    name: "copper cooling jacket",
    baseColor: [0.96, 0.45, 0.18, 0.98],
    metallic: 0.55,
    roughness: 0.24,
    doubleSided: true,
  },
  steel: {
    name: "brushed stainless steel",
    baseColor: [0.73, 0.78, 0.84, 1],
    metallic: 0.8,
    roughness: 0.22,
    doubleSided: true,
  },
  lightMetal: {
    name: "machined light alloy",
    baseColor: [0.86, 0.91, 0.95, 1],
    metallic: 0.65,
    roughness: 0.2,
    doubleSided: true,
  },
  darkMetal: {
    name: "dark heat-treated alloy",
    baseColor: [0.18, 0.23, 0.29, 1],
    metallic: 0.72,
    roughness: 0.28,
    doubleSided: true,
  },
  carbon: {
    name: "carbon composite liner",
    baseColor: [0.035, 0.042, 0.052, 1],
    metallic: 0,
    roughness: 0.62,
  },
  rubber: {
    name: "dark elastomer insulation",
    baseColor: [0.08, 0.075, 0.065, 1],
    metallic: 0,
    roughness: 0.7,
  },
  hot: {
    name: "hot combustion core",
    baseColor: [1, 0.43, 0.08, 0.88],
    metallic: 0,
    roughness: 0.18,
    alphaMode: "BLEND",
    emissive: [1, 0.22, 0.02],
    doubleSided: true,
  },
  heatRed: {
    name: "transparent hot turbine flow",
    baseColor: [1, 0.1, 0.02, 0.4],
    metallic: 0,
    roughness: 0.14,
    alphaMode: "BLEND",
    emissive: [1.3, 0.12, 0.02],
    doubleSided: true,
  },
  flame: {
    name: "bright flame throat",
    baseColor: [1, 0.82, 0.35, 0.82],
    metallic: 0,
    roughness: 0.12,
    alphaMode: "BLEND",
    emissive: [1.4, 0.72, 0.16],
    doubleSided: true,
  },
  plume: {
    name: "transparent exhaust plume",
    baseColor: [1, 0.38, 0.08, 0.33],
    metallic: 0,
    roughness: 0.08,
    alphaMode: "BLEND",
    emissive: [1.15, 0.28, 0.04],
    doubleSided: true,
  },
  pressureGold: {
    name: "transparent compressed airflow",
    baseColor: [1, 0.72, 0.08, 0.38],
    metallic: 0,
    roughness: 0.14,
    alphaMode: "BLEND",
    emissive: [0.8, 0.35, 0.02],
    doubleSided: true,
  },
};

function add(a: Vec3, b: Vec3): Vec3 {
  return [a[0] + b[0], a[1] + b[1], a[2] + b[2]];
}

function sub(a: Vec3, b: Vec3): Vec3 {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}

function mul(a: Vec3, value: number): Vec3 {
  return [a[0] * value, a[1] * value, a[2] * value];
}

function dot(a: Vec3, b: Vec3): number {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

function cross(a: Vec3, b: Vec3): Vec3 {
  return [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
}

function length(a: Vec3): number {
  return Math.hypot(a[0], a[1], a[2]);
}

function normalize(a: Vec3): Vec3 {
  const magnitude = length(a);
  if (magnitude <= 1e-9) return [0, 0, 1];
  return [a[0] / magnitude, a[1] / magnitude, a[2] / magnitude];
}

function faceNormal(a: Vec3, b: Vec3, c: Vec3): Vec3 {
  return normalize(cross(sub(b, a), sub(c, a)));
}

function cylindricalPoint(
  x: number,
  angle: number,
  radiusY: number,
  radiusZ = radiusY,
): Vec3 {
  return [x, Math.cos(angle) * radiusY, Math.sin(angle) * radiusZ];
}

function rotateAroundX(point: Vec3, angle: number): Vec3 {
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return [
    point[0],
    point[1] * cos - point[2] * sin,
    point[1] * sin + point[2] * cos,
  ];
}

class PropulsionGlbBuilder {
  private readonly primitives = new Map<MaterialKey, PrimitiveBuffer>();

  private primitive(material: MaterialKey): PrimitiveBuffer {
    const existing = this.primitives.get(material);
    if (existing) return existing;
    const created: PrimitiveBuffer = {
      positions: [],
      normals: [],
      indices: [],
    };
    this.primitives.set(material, created);
    return created;
  }

  private vertex(
    buffer: PrimitiveBuffer,
    position: Vec3,
    normal: Vec3,
  ): number {
    const index = buffer.positions.length / 3;
    buffer.positions.push(position[0], position[1], position[2]);
    buffer.normals.push(normal[0], normal[1], normal[2]);
    return index;
  }

  private tri(
    material: MaterialKey,
    a: Vec3,
    b: Vec3,
    c: Vec3,
    normal?: Vec3,
  ): void {
    const buffer = this.primitive(material);
    const n = normal ?? faceNormal(a, b, c);
    const ia = this.vertex(buffer, a, n);
    const ib = this.vertex(buffer, b, n);
    const ic = this.vertex(buffer, c, n);
    buffer.indices.push(ia, ib, ic);
  }

  private quad(
    material: MaterialKey,
    a: Vec3,
    b: Vec3,
    c: Vec3,
    d: Vec3,
    normals?: readonly [Vec3, Vec3, Vec3, Vec3],
  ): void {
    const buffer = this.primitive(material);
    const n = normals ?? [
      faceNormal(a, b, c),
      faceNormal(a, b, c),
      faceNormal(a, b, c),
      faceNormal(a, b, c),
    ];
    const ia = this.vertex(buffer, a, n[0]);
    const ib = this.vertex(buffer, b, n[1]);
    const ic = this.vertex(buffer, c, n[2]);
    const id = this.vertex(buffer, d, n[3]);
    buffer.indices.push(ia, ib, ic, ia, ic, id);
  }

  addBox(center: Vec3, size: Vec3, material: MaterialKey, rollRad = 0): void {
    const [sx, sy, sz] = [size[0] / 2, size[1] / 2, size[2] / 2];
    const localCorners: Vec3[] = [
      [-sx, -sy, -sz],
      [sx, -sy, -sz],
      [sx, sy, -sz],
      [-sx, sy, -sz],
      [-sx, -sy, sz],
      [sx, -sy, sz],
      [sx, sy, sz],
      [-sx, sy, sz],
    ];
    const corners = localCorners.map((corner) =>
      add(center, rotateAroundX(corner, rollRad)),
    );
    const normal = (value: Vec3) => normalize(rotateAroundX(value, rollRad));
    this.quad(material, corners[0], corners[1], corners[2], corners[3], [
      normal([0, 0, -1]),
      normal([0, 0, -1]),
      normal([0, 0, -1]),
      normal([0, 0, -1]),
    ]);
    this.quad(material, corners[4], corners[7], corners[6], corners[5], [
      normal([0, 0, 1]),
      normal([0, 0, 1]),
      normal([0, 0, 1]),
      normal([0, 0, 1]),
    ]);
    this.quad(material, corners[0], corners[4], corners[5], corners[1], [
      normal([0, -1, 0]),
      normal([0, -1, 0]),
      normal([0, -1, 0]),
      normal([0, -1, 0]),
    ]);
    this.quad(material, corners[2], corners[6], corners[7], corners[3], [
      normal([0, 1, 0]),
      normal([0, 1, 0]),
      normal([0, 1, 0]),
      normal([0, 1, 0]),
    ]);
    this.quad(material, corners[1], corners[5], corners[6], corners[2], [
      normal([1, 0, 0]),
      normal([1, 0, 0]),
      normal([1, 0, 0]),
      normal([1, 0, 0]),
    ]);
    this.quad(material, corners[0], corners[3], corners[7], corners[4], [
      normal([-1, 0, 0]),
      normal([-1, 0, 0]),
      normal([-1, 0, 0]),
      normal([-1, 0, 0]),
    ]);
  }

  addAirfoilBlade(options: {
    x: number;
    angle: number;
    innerRadius: number;
    outerRadius: number;
    rootChordM: number;
    tipChordM: number;
    sweepRad: number;
    camberRad: number;
    thicknessM: number;
    material: MaterialKey;
    edgeMaterial: MaterialKey;
  }): void {
    const chordSamples = [
      0, 0.025, 0.07, 0.15, 0.28, 0.44, 0.61, 0.76, 0.88, 0.96, 1,
    ] as const;
    const spanSamples = [0, 0.3, 0.64, 1] as const;
    const upper: Vec3[][] = [];
    const lower: Vec3[][] = [];

    for (const span of spanSamples) {
      const radius =
        options.innerRadius +
        (options.outerRadius - options.innerRadius) * span;
      const chord =
        options.rootChordM + (options.tipChordM - options.rootChordM) * span;
      const stationUpper: Vec3[] = [];
      const stationLower: Vec3[] = [];
      for (const chordFraction of chordSamples) {
        const thicknessProfile =
          5 *
          (0.2969 * Math.sqrt(chordFraction) -
            0.126 * chordFraction -
            0.3516 * chordFraction ** 2 +
            0.2843 * chordFraction ** 3 -
            0.1036 * chordFraction ** 4);
        const thicknessAngle =
          (options.thicknessM * thicknessProfile * (1 - span * 0.22)) /
          Math.max(radius, 0.12);
        const centerAngle =
          options.angle +
          options.sweepRad * span +
          options.camberRad * Math.sin(Math.PI * chordFraction);
        const x =
          options.x + (chordFraction - 0.5) * chord + span * chord * 0.08;
        stationUpper.push(
          cylindricalPoint(x, centerAngle + thicknessAngle, radius),
        );
        stationLower.push(
          cylindricalPoint(x, centerAngle - thicknessAngle, radius),
        );
      }
      upper.push(stationUpper);
      lower.push(stationLower);
    }

    for (let span = 0; span < spanSamples.length - 1; span += 1) {
      for (let chord = 0; chord < chordSamples.length - 1; chord += 1) {
        const surfaceMaterial =
          chord < 2 ? options.edgeMaterial : options.material;
        this.quad(
          surfaceMaterial,
          upper[span][chord],
          upper[span + 1][chord],
          upper[span + 1][chord + 1],
          upper[span][chord + 1],
        );
        this.quad(
          surfaceMaterial,
          lower[span][chord + 1],
          lower[span + 1][chord + 1],
          lower[span + 1][chord],
          lower[span][chord],
        );
      }
    }

    for (let chord = 0; chord < chordSamples.length - 1; chord += 1) {
      this.quad(
        options.material,
        lower[0][chord],
        upper[0][chord],
        upper[0][chord + 1],
        lower[0][chord + 1],
      );
      const tip = spanSamples.length - 1;
      this.quad(
        options.material,
        upper[tip][chord],
        lower[tip][chord],
        lower[tip][chord + 1],
        upper[tip][chord + 1],
      );
    }
  }

  addFrustum(
    centerX: number,
    lengthM: number,
    startRadius: number,
    endRadius: number,
    material: MaterialKey,
    options: {
      center?: Vec3;
      radiusZScale?: number;
      segments?: number;
      angleStart?: number;
      angleEnd?: number;
      capStart?: boolean;
      capEnd?: boolean;
    } = {},
  ): void {
    const segments = options.segments ?? 72;
    const center = options.center ?? [0, 0, 0];
    const radiusZScale = options.radiusZScale ?? 1;
    const angleStart = options.angleStart ?? 0;
    const angleEnd = options.angleEnd ?? Math.PI * 2;
    const x0 = centerX - lengthM / 2;
    const x1 = centerX + lengthM / 2;
    const steps = Math.max(4, segments);
    for (let i = 0; i < steps; i += 1) {
      const a0 = angleStart + ((angleEnd - angleStart) * i) / steps;
      const a1 = angleStart + ((angleEnd - angleStart) * (i + 1)) / steps;
      const p00 = add(
        center,
        cylindricalPoint(x0, a0, startRadius, startRadius * radiusZScale),
      );
      const p01 = add(
        center,
        cylindricalPoint(x0, a1, startRadius, startRadius * radiusZScale),
      );
      const p10 = add(
        center,
        cylindricalPoint(x1, a0, endRadius, endRadius * radiusZScale),
      );
      const p11 = add(
        center,
        cylindricalPoint(x1, a1, endRadius, endRadius * radiusZScale),
      );
      const n0 = normalize([0, Math.cos(a0), Math.sin(a0) / radiusZScale]);
      const n1 = normalize([0, Math.cos(a1), Math.sin(a1) / radiusZScale]);
      this.quad(material, p00, p10, p11, p01, [n0, n0, n1, n1]);
      if (options.capStart) {
        const centerStart = add(center, [x0, 0, 0]);
        this.tri(material, centerStart, p01, p00, [-1, 0, 0]);
      }
      if (options.capEnd) {
        const centerEnd = add(center, [x1, 0, 0]);
        this.tri(material, centerEnd, p10, p11, [1, 0, 0]);
      }
    }
  }

  addAnnularRing(
    centerX: number,
    thicknessM: number,
    innerR: number,
    outerR: number,
    material: MaterialKey,
    options: { center?: Vec3 } = {},
  ): void {
    const center = options.center ?? [0, 0, 0];
    const x0 = centerX - thicknessM / 2;
    const x1 = centerX + thicknessM / 2;
    const segments = 72;
    for (let i = 0; i < segments; i += 1) {
      const a0 = (Math.PI * 2 * i) / segments;
      const a1 = (Math.PI * 2 * (i + 1)) / segments;
      const o00 = add(center, cylindricalPoint(x0, a0, outerR));
      const o01 = add(center, cylindricalPoint(x0, a1, outerR));
      const o10 = add(center, cylindricalPoint(x1, a0, outerR));
      const o11 = add(center, cylindricalPoint(x1, a1, outerR));
      const i00 = add(center, cylindricalPoint(x0, a0, innerR));
      const i01 = add(center, cylindricalPoint(x0, a1, innerR));
      const i10 = add(center, cylindricalPoint(x1, a0, innerR));
      const i11 = add(center, cylindricalPoint(x1, a1, innerR));
      const no0 = normalize([0, Math.cos(a0), Math.sin(a0)]);
      const no1 = normalize([0, Math.cos(a1), Math.sin(a1)]);
      const ni0 = mul(no0, -1);
      const ni1 = mul(no1, -1);
      this.quad(material, o00, o10, o11, o01, [no0, no0, no1, no1]);
      this.quad(material, i01, i11, i10, i00, [ni1, ni1, ni0, ni0]);
      this.quad(material, o00, o01, i01, i00, [
        [-1, 0, 0],
        [-1, 0, 0],
        [-1, 0, 0],
        [-1, 0, 0],
      ]);
      this.quad(material, o10, i10, i11, o11, [
        [1, 0, 0],
        [1, 0, 0],
        [1, 0, 0],
        [1, 0, 0],
      ]);
    }
  }

  addPartialAnnularRing(
    centerX: number,
    thicknessM: number,
    innerR: number,
    outerR: number,
    material: MaterialKey,
    angleStart: number,
    angleEnd: number,
    segments = 72,
  ): void {
    const x0 = centerX - thicknessM / 2;
    const x1 = centerX + thicknessM / 2;
    const steps = Math.max(4, segments);
    for (let i = 0; i < steps; i += 1) {
      const a0 = angleStart + ((angleEnd - angleStart) * i) / steps;
      const a1 = angleStart + ((angleEnd - angleStart) * (i + 1)) / steps;
      const o00 = cylindricalPoint(x0, a0, outerR);
      const o01 = cylindricalPoint(x0, a1, outerR);
      const o10 = cylindricalPoint(x1, a0, outerR);
      const o11 = cylindricalPoint(x1, a1, outerR);
      const i00 = cylindricalPoint(x0, a0, innerR);
      const i01 = cylindricalPoint(x0, a1, innerR);
      const i10 = cylindricalPoint(x1, a0, innerR);
      const i11 = cylindricalPoint(x1, a1, innerR);
      const no0 = normalize([0, Math.cos(a0), Math.sin(a0)]);
      const no1 = normalize([0, Math.cos(a1), Math.sin(a1)]);
      const ni0 = mul(no0, -1);
      const ni1 = mul(no1, -1);
      this.quad(material, o00, o10, o11, o01, [no0, no0, no1, no1]);
      this.quad(material, i01, i11, i10, i00, [ni1, ni1, ni0, ni0]);
      this.quad(material, o00, o01, i01, i00);
      this.quad(material, o10, i10, i11, o11);
    }
    for (const angle of [angleStart, angleEnd]) {
      this.quad(
        material,
        cylindricalPoint(x0, angle, outerR),
        cylindricalPoint(x0, angle, innerR),
        cylindricalPoint(x1, angle, innerR),
        cylindricalPoint(x1, angle, outerR),
      );
    }
  }

  addEllipsoid(
    center: Vec3,
    radii: Vec3,
    material: MaterialKey,
    latSegments = 24,
    lonSegments = 48,
  ): void {
    for (let lat = 0; lat < latSegments; lat += 1) {
      const p0 = -Math.PI / 2 + (Math.PI * lat) / latSegments;
      const p1 = -Math.PI / 2 + (Math.PI * (lat + 1)) / latSegments;
      for (let lon = 0; lon < lonSegments; lon += 1) {
        const t0 = (Math.PI * 2 * lon) / lonSegments;
        const t1 = (Math.PI * 2 * (lon + 1)) / lonSegments;
        const point = (p: number, t: number): Vec3 => [
          center[0] + Math.sin(p) * radii[0],
          center[1] + Math.cos(p) * Math.cos(t) * radii[1],
          center[2] + Math.cos(p) * Math.sin(t) * radii[2],
        ];
        const normal = (p: Vec3): Vec3 =>
          normalize([
            (p[0] - center[0]) / (radii[0] * radii[0]),
            (p[1] - center[1]) / (radii[1] * radii[1]),
            (p[2] - center[2]) / (radii[2] * radii[2]),
          ]);
        const a = point(p0, t0);
        const b = point(p1, t0);
        const c = point(p1, t1);
        const d = point(p0, t1);
        this.quad(material, a, b, c, d, [
          normal(a),
          normal(b),
          normal(c),
          normal(d),
        ]);
      }
    }
  }

  addTube(
    points: Vec3[],
    radius: number,
    material: MaterialKey,
    segments = 18,
  ): void {
    for (let pointIndex = 0; pointIndex < points.length - 1; pointIndex += 1) {
      const start = points[pointIndex];
      const end = points[pointIndex + 1];
      const axis = normalize(sub(end, start));
      const helper: Vec3 =
        Math.abs(dot(axis, [0, 0, 1])) < 0.82 ? [0, 0, 1] : [0, 1, 0];
      const u = normalize(cross(axis, helper));
      const v = normalize(cross(u, axis));
      for (let i = 0; i < segments; i += 1) {
        const a0 = (Math.PI * 2 * i) / segments;
        const a1 = (Math.PI * 2 * (i + 1)) / segments;
        const radial = (angle: number): Vec3 =>
          add(
            mul(u, Math.cos(angle) * radius),
            mul(v, Math.sin(angle) * radius),
          );
        const r0 = radial(a0);
        const r1 = radial(a1);
        this.quad(
          material,
          add(start, r0),
          add(end, r0),
          add(end, r1),
          add(start, r1),
          [normalize(r0), normalize(r0), normalize(r1), normalize(r1)],
        );
      }
    }
  }

  addBellNozzle(
    centerX: number,
    lengthM: number,
    throatR: number,
    exitR: number,
    material: MaterialKey,
    options: {
      angleStart?: number;
      angleEnd?: number;
      axialSegments?: number;
      radialSegments?: number;
    } = {},
  ): void {
    const axial = options.axialSegments ?? 20;
    const radial = options.radialSegments ?? 72;
    const angleStart = options.angleStart ?? 0;
    const angleEnd = options.angleEnd ?? Math.PI * 2;
    const x0 = centerX - lengthM / 2;
    for (let ix = 0; ix < axial; ix += 1) {
      const t0 = ix / axial;
      const t1 = (ix + 1) / axial;
      const radius = (t: number) =>
        throatR + (exitR - throatR) * (0.18 * t + 0.82 * Math.pow(t, 0.58));
      for (let ir = 0; ir < radial; ir += 1) {
        const a0 = angleStart + ((angleEnd - angleStart) * ir) / radial;
        const a1 = angleStart + ((angleEnd - angleStart) * (ir + 1)) / radial;
        const p = (t: number, angle: number): Vec3 => [
          x0 + lengthM * t,
          Math.cos(angle) * radius(t),
          Math.sin(angle) * radius(t),
        ];
        const n = (angle: number): Vec3 =>
          normalize([0.22, Math.cos(angle), Math.sin(angle)]);
        this.quad(material, p(t0, a0), p(t1, a0), p(t1, a1), p(t0, a1), [
          n(a0),
          n(a0),
          n(a1),
          n(a1),
        ]);
      }
    }
  }

  addRotorDisk(
    x: number,
    radius: number,
    bladeCount: number,
    material: MaterialKey,
  ): void {
    this.addAnnularRing(x, 0.12, radius * 0.22, radius * 0.38, "steel");
    this.addAnnularRing(
      x + 0.04,
      0.08,
      radius * 0.42,
      radius * 0.48,
      "darkMetal",
    );
    for (let i = 0; i < bladeCount; i += 1) {
      const angle = (Math.PI * 2 * i) / bladeCount;
      const bladeCenter: Vec3 = [
        x,
        Math.cos(angle) * radius * 0.58,
        Math.sin(angle) * radius * 0.58,
      ];
      this.addBox(
        bladeCenter,
        [0.1, radius * 0.14, radius * 0.68],
        material,
        angle + 0.38,
      );
    }
  }

  addShockSheet(
    points: readonly [Vec3, Vec3, Vec3, Vec3],
    material: MaterialKey,
  ): void {
    this.quad(material, points[0], points[1], points[2], points[3]);
  }

  /**
   * Adds a closed, axially extruded trapezoidal section. Unlike addBox this
   * preserves deliberate inlet/nozzle slopes along the engine axis, so a
   * compression ramp or duct wall has real thickness and cut faces.
   */
  addPrismaticSection(options: {
    x0: number;
    x1: number;
    halfWidth0: number;
    halfWidth1: number;
    lowerZ0: number;
    upperZ0: number;
    lowerZ1: number;
    upperZ1: number;
    material: MaterialKey;
  }): void {
    const {
      x0,
      x1,
      halfWidth0,
      halfWidth1,
      lowerZ0,
      upperZ0,
      lowerZ1,
      upperZ1,
      material,
    } = options;
    const a: Vec3 = [x0, -halfWidth0, lowerZ0];
    const b: Vec3 = [x0, halfWidth0, lowerZ0];
    const c: Vec3 = [x0, halfWidth0, upperZ0];
    const d: Vec3 = [x0, -halfWidth0, upperZ0];
    const e: Vec3 = [x1, -halfWidth1, lowerZ1];
    const f: Vec3 = [x1, halfWidth1, lowerZ1];
    const g: Vec3 = [x1, halfWidth1, upperZ1];
    const h: Vec3 = [x1, -halfWidth1, upperZ1];

    this.quad(material, a, e, f, b);
    this.quad(material, d, c, g, h);
    this.quad(material, b, f, g, c);
    this.quad(material, a, d, h, e);
    this.quad(material, a, b, c, d);
    this.quad(material, e, h, g, f);
  }

  /**
   * Lofts a continuous rectangular flow volume through multiple stations.
   * Variable centreline, width, and height produce tapered reaction ribbons
   * and plume layers without disconnected rods or a single box primitive.
   */
  addLoftedFlowVolume(
    stations: ReadonlyArray<{
      x: number;
      centerY: number;
      halfWidth: number;
      centerZ: number;
      halfHeight: number;
    }>,
    material: MaterialKey,
  ): void {
    if (stations.length < 2) return;
    const corners = (station: (typeof stations)[number]) => {
      const { x, centerY, halfWidth, centerZ, halfHeight } = station;
      return [
        [x, centerY - halfWidth, centerZ - halfHeight],
        [x, centerY + halfWidth, centerZ - halfHeight],
        [x, centerY + halfWidth, centerZ + halfHeight],
        [x, centerY - halfWidth, centerZ + halfHeight],
      ] as const satisfies readonly [Vec3, Vec3, Vec3, Vec3];
    };

    for (let index = 0; index < stations.length - 1; index += 1) {
      const start = corners(stations[index]!);
      const end = corners(stations[index + 1]!);
      this.quad(material, start[0], end[0], end[1], start[1]);
      this.quad(material, start[3], start[2], end[2], end[3]);
      this.quad(material, start[1], end[1], end[2], start[2]);
      this.quad(material, start[0], start[3], end[3], end[0]);
    }

    const first = corners(stations[0]!);
    const last = corners(stations[stations.length - 1]!);
    this.quad(material, first[0], first[1], first[2], first[3]);
    this.quad(material, last[0], last[3], last[2], last[1]);
  }

  addStarGrainSegment(
    centerX: number,
    lengthM: number,
    outerRadius: number,
    boreValleyRadius: number,
    boreTipRadius: number,
    lobes: number,
    material: MaterialKey,
    options: {
      angleStart?: number;
      angleEnd?: number;
      angularSegments?: number;
      phaseRad?: number;
    } = {},
  ): void {
    const angleStart = options.angleStart ?? 0;
    const angleEnd = options.angleEnd ?? Math.PI * 2;
    const angularSegments = Math.max(
      lobes * 12,
      options.angularSegments ?? lobes * 24,
    );
    const phaseRad = options.phaseRad ?? 0;
    const x0 = centerX - lengthM / 2;
    const x1 = centerX + lengthM / 2;
    const boreRadius = (angle: number): number => {
      const lobe = 0.5 + 0.5 * Math.cos(lobes * (angle + phaseRad));
      return (
        boreValleyRadius +
        (boreTipRadius - boreValleyRadius) * Math.pow(lobe, 1.85)
      );
    };

    for (let i = 0; i < angularSegments; i += 1) {
      const a0 = angleStart + ((angleEnd - angleStart) * i) / angularSegments;
      const a1 =
        angleStart + ((angleEnd - angleStart) * (i + 1)) / angularSegments;
      const outer00 = cylindricalPoint(x0, a0, outerRadius);
      const outer01 = cylindricalPoint(x0, a1, outerRadius);
      const outer10 = cylindricalPoint(x1, a0, outerRadius);
      const outer11 = cylindricalPoint(x1, a1, outerRadius);
      const inner00 = cylindricalPoint(x0, a0, boreRadius(a0));
      const inner01 = cylindricalPoint(x0, a1, boreRadius(a1));
      const inner10 = cylindricalPoint(x1, a0, boreRadius(a0));
      const inner11 = cylindricalPoint(x1, a1, boreRadius(a1));
      const outerNormal0 = normalize([0, Math.cos(a0), Math.sin(a0)]);
      const outerNormal1 = normalize([0, Math.cos(a1), Math.sin(a1)]);
      const innerNormal0 = mul(outerNormal0, -1);
      const innerNormal1 = mul(outerNormal1, -1);

      this.quad(material, outer00, outer10, outer11, outer01, [
        outerNormal0,
        outerNormal0,
        outerNormal1,
        outerNormal1,
      ]);
      this.quad(material, inner01, inner11, inner10, inner00, [
        innerNormal1,
        innerNormal1,
        innerNormal0,
        innerNormal0,
      ]);
      this.quad(material, outer00, outer01, inner01, inner00, [
        [-1, 0, 0],
        [-1, 0, 0],
        [-1, 0, 0],
        [-1, 0, 0],
      ]);
      this.quad(material, outer10, inner10, inner11, outer11, [
        [1, 0, 0],
        [1, 0, 0],
        [1, 0, 0],
        [1, 0, 0],
      ]);
    }

    if (angleEnd - angleStart < Math.PI * 2 - 1e-4) {
      for (const angle of [angleStart, angleEnd]) {
        const outer0 = cylindricalPoint(x0, angle, outerRadius);
        const outer1 = cylindricalPoint(x1, angle, outerRadius);
        const inner0 = cylindricalPoint(x0, angle, boreRadius(angle));
        const inner1 = cylindricalPoint(x1, angle, boreRadius(angle));
        this.quad(material, outer0, inner0, inner1, outer1);
      }
    }
  }

  buildGlb(): ArrayBuffer {
    const orderedKeys = Object.keys(MATERIALS) as MaterialKey[];
    const usedKeys = orderedKeys.filter((key) => {
      const primitive = this.primitives.get(key);
      return primitive && primitive.indices.length > 0;
    });
    const materials = usedKeys.map((key) => {
      const spec = MATERIALS[key];
      return {
        name: spec.name,
        pbrMetallicRoughness: {
          baseColorFactor: spec.baseColor,
          metallicFactor: spec.metallic,
          roughnessFactor: spec.roughness,
        },
        ...(spec.alphaMode ? { alphaMode: spec.alphaMode } : {}),
        ...(spec.doubleSided ? { doubleSided: true } : {}),
        ...(spec.emissive ? { emissiveFactor: spec.emissive } : {}),
      };
    });

    const materialIndex = new Map<MaterialKey, number>();
    usedKeys.forEach((key, index) => materialIndex.set(key, index));

    const chunks: Uint8Array[] = [];
    const bufferViews: Array<{
      buffer: 0;
      byteOffset: number;
      byteLength: number;
      target: number;
    }> = [];
    const accessors: AccessorSpec[] = [];
    const primitives: Array<{
      attributes: { POSITION: number; NORMAL: number };
      indices: number;
      material: number;
    }> = [];

    const appendBytes = (bytes: Uint8Array, target: number): number => {
      const byteOffset = chunks.reduce(
        (sum, chunk) => sum + chunk.byteLength,
        0,
      );
      chunks.push(bytes);
      while (
        chunks.reduce((sum, chunk) => sum + chunk.byteLength, 0) % 4 !==
        0
      ) {
        chunks.push(new Uint8Array([0]));
      }
      bufferViews.push({
        buffer: 0,
        byteOffset,
        byteLength: bytes.byteLength,
        target,
      });
      return bufferViews.length - 1;
    };

    const toFloatBytes = (values: number[]): Uint8Array =>
      new Uint8Array(new Float32Array(values).buffer);
    const toIndexBytes = (values: number[]): Uint8Array =>
      new Uint8Array(new Uint32Array(values).buffer);

    const positionBounds = (
      positions: number[],
    ): { min: number[]; max: number[] } => {
      const min = [
        Number.POSITIVE_INFINITY,
        Number.POSITIVE_INFINITY,
        Number.POSITIVE_INFINITY,
      ];
      const max = [
        Number.NEGATIVE_INFINITY,
        Number.NEGATIVE_INFINITY,
        Number.NEGATIVE_INFINITY,
      ];
      for (let i = 0; i < positions.length; i += 3) {
        for (let axis = 0; axis < 3; axis += 1) {
          min[axis] = Math.min(min[axis], positions[i + axis]);
          max[axis] = Math.max(max[axis], positions[i + axis]);
        }
      }
      return { min, max };
    };

    for (const key of usedKeys) {
      const primitive = this.primitives.get(key);
      if (!primitive) continue;
      const indexView = appendBytes(toIndexBytes(primitive.indices), 34963);
      const indexAccessor =
        accessors.push({
          bufferView: indexView,
          componentType: 5125,
          count: primitive.indices.length,
          type: "SCALAR",
        }) - 1;
      const positionView = appendBytes(
        toFloatBytes(primitive.positions),
        34962,
      );
      const bounds = positionBounds(primitive.positions);
      const positionAccessor =
        accessors.push({
          bufferView: positionView,
          componentType: 5126,
          count: primitive.positions.length / 3,
          type: "VEC3",
          min: bounds.min,
          max: bounds.max,
        }) - 1;
      const normalView = appendBytes(toFloatBytes(primitive.normals), 34962);
      const normalAccessor =
        accessors.push({
          bufferView: normalView,
          componentType: 5126,
          count: primitive.normals.length / 3,
          type: "VEC3",
        }) - 1;
      primitives.push({
        attributes: { POSITION: positionAccessor, NORMAL: normalAccessor },
        indices: indexAccessor,
        material: materialIndex.get(key) ?? 0,
      });
    }

    const binLength = chunks.reduce((sum, chunk) => sum + chunk.byteLength, 0);
    const bin = new Uint8Array(binLength);
    let offset = 0;
    for (const chunk of chunks) {
      bin.set(chunk, offset);
      offset += chunk.byteLength;
    }

    const gltf = {
      asset: {
        version: "2.0",
        generator: "JIHAD propulsion Cesium inspection GLB",
      },
      scene: 0,
      scenes: [{ nodes: [0] }],
      nodes: [{ name: "Cesium propulsion inspection model", mesh: 0 }],
      meshes: [{ name: "interactive propulsion cutaway", primitives }],
      materials,
      buffers: [{ byteLength: bin.byteLength }],
      bufferViews,
      accessors,
    };

    const jsonBytes = new TextEncoder().encode(JSON.stringify(gltf));
    const paddedJson = pad4(jsonBytes, 0x20);
    const paddedBin = pad4(bin, 0);
    const totalLength =
      12 + 8 + paddedJson.byteLength + 8 + paddedBin.byteLength;
    const output = new ArrayBuffer(totalLength);
    const view = new DataView(output);
    let cursor = 0;
    view.setUint32(cursor, 0x46546c67, true);
    cursor += 4;
    view.setUint32(cursor, 2, true);
    cursor += 4;
    view.setUint32(cursor, totalLength, true);
    cursor += 4;
    view.setUint32(cursor, paddedJson.byteLength, true);
    cursor += 4;
    view.setUint32(cursor, 0x4e4f534a, true);
    cursor += 4;
    new Uint8Array(output, cursor, paddedJson.byteLength).set(paddedJson);
    cursor += paddedJson.byteLength;
    view.setUint32(cursor, paddedBin.byteLength, true);
    cursor += 4;
    view.setUint32(cursor, 0x004e4942, true);
    cursor += 4;
    new Uint8Array(output, cursor, paddedBin.byteLength).set(paddedBin);
    return output;
  }
}

function pad4(bytes: Uint8Array, fill: number): Uint8Array {
  const padded = new Uint8Array(Math.ceil(bytes.byteLength / 4) * 4);
  padded.fill(fill);
  padded.set(bytes);
  return padded;
}

function addStudioBase(
  builder: PropulsionGlbBuilder,
  kind?: Exclude<StageKind, "coast">,
): void {
  const baseLength =
    kind === "liquid" ? 13.0 : kind === "scramjet" ? 13.3 : 15.1;
  const baseWidth = kind === "scramjet" ? 4.15 : 3.05;
  const baseCenterZ = kind === "scramjet" ? -1.5 : -1.92;
  const baseEdgeZ = kind === "scramjet" ? -1.34 : -1.76;
  builder.addBox(
    [0.1, 0, baseCenterZ],
    [baseLength, baseWidth, 0.16],
    kind === "turbofan" ? "turbofanMount" : "darkMetal",
  );
  if (
    kind !== "liquid" &&
    kind !== "hybrid" &&
    kind !== "turbojet" &&
    kind !== "ramjet" &&
    kind !== "scramjet"
  ) {
    builder.addBox([-4.8, 0, -1.32], [1.25, 1.75, 0.82], "steel");
  }
  if (
    kind !== "liquid" &&
    kind !== "hybrid" &&
    kind !== "turbofan" &&
    kind !== "turbojet" &&
    kind !== "ramjet" &&
    kind !== "scramjet"
  ) {
    builder.addBox([3.7, 0, -1.32], [1.35, 1.75, 0.82], "steel");
  }
  builder.addTube(
    [
      [kind === "liquid" ? -6.25 : -7.25, -1.36, baseEdgeZ],
      [kind === "liquid" ? 6.45 : 7.8, -1.36, baseEdgeZ],
    ],
    0.015,
    "blue",
    8,
  );
}

function addRamjetShockTrain(builder: PropulsionGlbBuilder): void {
  // Two translucent conical sheets originate at real centerbody/cowl
  // discontinuities. They are continuous surfaces, not compressor-like rings.
  builder.addFrustum(-5.76, 1.34, 0.055, 1.08, "ramjetShock", {
    segments: 96,
  });
  builder.addFrustum(-4.86, 1.18, 0.5, 1.08, "ramjetShock", {
    segments: 96,
  });

  // Restrained generator traces separate shock edges from both the darker
  // compressed annulus and the pale cowl without becoming a neon wireframe.
  for (const angle of [-0.44, 0.44, 2.7, 3.58]) {
    builder.addTube(
      [
        cylindricalPoint(-6.42, angle, 0.06),
        cylindricalPoint(-5.08, angle, 1.08),
      ],
      0.012,
      "ramjetShockEdge",
      10,
    );
    builder.addTube(
      [
        cylindricalPoint(-5.42, angle, 0.48),
        cylindricalPoint(-4.27, angle, 1.05),
      ],
      0.011,
      "ramjetShockEdge",
      10,
    );
  }
}

function addRamjetLinerPorts(builder: PropulsionGlbBuilder): void {
  // Staggered radial port sleeves sit on the liner rather than pretending to
  // be freestanding rings. The near-side cutaway exposes their real depth.
  for (let axial = 0; axial < 6; axial += 1) {
    const x = -0.08 + axial * 0.43;
    for (let port = 0; port < 12; port += 1) {
      const angle = -0.46 * Math.PI + (Math.PI * 1.02 * port) / 11;
      const stagger = axial % 2 === 0 ? 0 : Math.PI / 24;
      const outer = cylindricalPoint(x, angle + stagger, 0.83);
      const inner = cylindricalPoint(x, angle + stagger, 0.71);
      builder.addTube([outer, inner], 0.027, "ramjetPortEdge", 12);
    }
  }
}

function addRamjetInjectorManifold(builder: PropulsionGlbBuilder): void {
  builder.addAnnularRing(-0.72, 0.09, 0.86, 1.02, "ramjetFuelHardware");
  builder.addTube(
    [
      [-1.48, 0.94, 0.54],
      [-0.72, 0.94, 0.54],
      [-0.72, 0.79, 0.38],
    ],
    0.045,
    "ramjetFuelHardware",
    14,
  );
  for (let injector = 0; injector < 10; injector += 1) {
    const angle = -0.44 * Math.PI + (Math.PI * injector) / 9;
    builder.addTube(
      [
        cylindricalPoint(-0.72, angle, 0.94),
        cylindricalPoint(-0.51, angle, 0.74),
        cylindricalPoint(-0.32, angle, 0.52),
      ],
      0.026,
      "ramjetFuelHardware",
      12,
    );
    builder.addFrustum(-0.27, 0.14, 0.055, 0.024, "ramjetFuelHardware", {
      center: [0, Math.cos(angle) * 0.49, Math.sin(angle) * 0.49],
      segments: 20,
      capStart: true,
    });
  }
}

function addRamjetFlameholders(builder: PropulsionGlbBuilder): void {
  // Four attached vee gutters, each with two legs converging downstream.
  // They create recirculation zones without suggesting rotating hardware.
  for (const angle of [-1.12, -0.38, 0.38, 1.12]) {
    const rootA = cylindricalPoint(-0.12, angle - 0.17, 0.74);
    const rootB = cylindricalPoint(-0.12, angle + 0.17, 0.74);
    const apex = cylindricalPoint(0.22, angle, 0.5);
    builder.addTube([rootA, apex], 0.052, "ramjetFlameholder", 14);
    builder.addTube([rootB, apex], 0.052, "ramjetFlameholder", 14);
    builder.addTube(
      [cylindricalPoint(-0.12, angle, 0.9), rootA],
      0.03,
      "ramjetFlameholder",
      12,
    );
  }
}

function addRamjetCutawayEdges(builder: PropulsionGlbBuilder): void {
  for (const angle of [-0.53 * Math.PI, 0.53 * Math.PI]) {
    builder.addTube(
      [
        cylindricalPoint(-5.78, angle, 1.32),
        cylindricalPoint(-2.0, angle, 1.18),
        cylindricalPoint(2.55, angle, 1.14),
        cylindricalPoint(3.2, angle, 0.62),
        cylindricalPoint(5.58, angle, 0.95),
      ],
      0.038,
      "ramjetCutEdge",
      12,
    );
  }
  for (const flange of [
    { x: -5.78, inner: 1.02, outer: 1.2 },
    { x: -2.0, inner: 1.02, outer: 1.2 },
    { x: 2.55, inner: 0.88, outer: 1.16 },
    { x: 3.2, inner: 0.44, outer: 0.66 },
    { x: 5.58, inner: 0.82, outer: 0.98 },
  ]) {
    builder.addPartialAnnularRing(
      flange.x,
      0.065,
      flange.inner,
      flange.outer,
      "ramjetCutEdge",
      -0.53 * Math.PI,
      0.53 * Math.PI,
      68,
    );
  }
}

function addRamjetInspectionCradle(builder: PropulsionGlbBuilder): void {
  for (const x of [-3.7, 2.35]) {
    builder.addFrustum(x, 0.18, 1.18, 1.18, "ramjetMount", {
      angleStart: Math.PI,
      angleEnd: Math.PI * 2,
      segments: 72,
    });
    builder.addBox([x, 0, -1.43], [0.34, 1.62, 0.12], "ramjetMount");
    for (const y of [-0.66, 0.66]) {
      builder.addTube(
        [
          [x, y, -1.42],
          [x, y * 0.72, -1.08],
          [x, y * 0.5, -0.8],
        ],
        0.044,
        "ramjetMount",
        12,
      );
    }
  }
  for (const y of [-0.78, 0.78]) {
    builder.addTube(
      [
        [-3.7, y, -1.46],
        [-0.7, y, -1.47],
        [2.35, y, -1.46],
      ],
      0.045,
      "ramjetMount",
      12,
    );
  }
}

function addScramjetRampInlet(builder: PropulsionGlbBuilder): void {
  const ramps = [
    {
      x0: -5.92,
      x1: -4.72,
      width0: 1.72,
      width1: 1.55,
      surface0: -1.02,
      surface1: -0.58,
    },
    {
      x0: -4.72,
      x1: -3.58,
      width0: 1.55,
      width1: 1.39,
      surface0: -0.58,
      surface1: -0.27,
    },
    {
      x0: -3.58,
      x1: -2.52,
      width0: 1.39,
      width1: 1.22,
      surface0: -0.27,
      surface1: -0.09,
    },
  ] as const;

  for (const ramp of ramps) {
    builder.addPrismaticSection({
      x0: ramp.x0,
      x1: ramp.x1,
      halfWidth0: ramp.width0,
      halfWidth1: ramp.width1,
      lowerZ0: ramp.surface0 - 0.18,
      upperZ0: ramp.surface0,
      lowerZ1: ramp.surface1 - 0.18,
      upperZ1: ramp.surface1,
      material: "scramjetCompressionSurface",
    });
    for (const ySign of [-1, 1]) {
      builder.addTube(
        [
          [ramp.x0, ySign * ramp.width0, ramp.surface0],
          [ramp.x1, ySign * ramp.width1, ramp.surface1],
        ],
        0.024,
        "scramjetCutEdge",
        12,
      );
    }
  }

  // The dorsal forebody is a wide, load-bearing vehicle wedge rather than a
  // thin test tube. Its service side is cut away while the far-side chine and
  // cowl fence make the captured inlet volume legible from three quarters.
  builder.addPrismaticSection({
    x0: -5.86,
    x1: -2.46,
    halfWidth0: 1.68,
    halfWidth1: 1.25,
    lowerZ0: 0.48,
    upperZ0: 0.74,
    lowerZ1: 0.4,
    upperZ1: 0.76,
    material: "scramjetShell",
  });
  builder.addBox([-4.18, 1.48, -0.08], [3.46, 0.16, 1.34], "scramjetShell");
  builder.addPrismaticSection({
    x0: -5.78,
    x1: -2.48,
    halfWidth0: 1.78,
    halfWidth1: 1.3,
    lowerZ0: -1.17,
    upperZ0: -1.03,
    lowerZ1: -0.24,
    upperZ1: -0.1,
    material: "scramjetShell",
  });

  // The cowl begins over the final ramp and captures the compressed stream.
  builder.addPrismaticSection({
    x0: -3.62,
    x1: -2.46,
    halfWidth0: 1.42,
    halfWidth1: 1.23,
    lowerZ0: 0.35,
    upperZ0: 0.5,
    lowerZ1: 0.34,
    upperZ1: 0.49,
    material: "scramjetCompressionSurface",
  });
  builder.addTube(
    [
      [-3.62, -1.42, 0.35],
      [-3.62, 1.42, 0.35],
    ],
    0.038,
    "scramjetCutEdge",
    14,
  );
  for (const ySign of [-1, 1]) {
    builder.addTube(
      [
        [-5.86, ySign * 1.68, 0.74],
        [-4.72, ySign * 1.55, 0.75],
        [-3.58, ySign * 1.39, 0.76],
        [-2.46, ySign * 1.25, 0.76],
      ],
      0.033,
      "scramjetCutEdge",
      14,
    );
  }

  // Sparse access fasteners: enough to read as an instrumented flight article
  // without becoming a microphone grille.
  for (let station = 0; station < 7; station += 1) {
    const x = -5.55 + station * 0.43;
    const rampTop =
      x < -4.72
        ? -1.02 + ((x + 5.92) / 1.2) * 0.44
        : x < -3.58
          ? -0.58 + ((x + 4.72) / 1.14) * 0.31
          : -0.27 + ((x + 3.58) / 1.06) * 0.18;
    builder.addEllipsoid(
      [x, 1.35 + Math.max(0, -x - 3.1) * 0.11, rampTop + 0.03],
      [0.026, 0.026, 0.018],
      "scramjetCutEdge",
      8,
      10,
    );
  }
}

function addScramjetShockDiagnostics(builder: PropulsionGlbBuilder): void {
  const shocks = [
    {
      root: [-5.84, -0.99] as const,
      impinge: [-4.62, 0.42] as const,
      width: 1.66,
    },
    {
      root: [-4.68, -0.55] as const,
      impinge: [-3.5, 0.37] as const,
      width: 1.49,
    },
    {
      root: [-3.54, -0.24] as const,
      impinge: [-2.5, 0.34] as const,
      width: 1.32,
    },
  ] as const;
  for (const shock of shocks) {
    builder.addShockSheet(
      [
        [shock.root[0], -shock.width, shock.root[1]],
        [shock.impinge[0], -shock.width * 0.76, shock.impinge[1]],
        [shock.impinge[0], shock.width * 0.76, shock.impinge[1]],
        [shock.root[0], shock.width, shock.root[1]],
      ],
      "scramjetShock",
    );
    builder.addTube(
      [
        [shock.root[0], -shock.width, shock.root[1]],
        [shock.impinge[0], -shock.width * 0.76, shock.impinge[1]],
      ],
      0.014,
      "scramjetShockTrace",
      10,
    );
    builder.addTube(
      [
        [shock.root[0], -shock.width, shock.root[1]],
        [shock.root[0], shock.width, shock.root[1]],
      ],
      0.013,
      "scramjetShockTrace",
      10,
    );
    builder.addTube(
      [
        [shock.impinge[0], -shock.width * 0.76, shock.impinge[1]],
        [shock.impinge[0], shock.width * 0.76, shock.impinge[1]],
      ],
      0.012,
      "scramjetShockTrace",
      10,
    );
  }
}

function addScramjetIsolator(builder: PropulsionGlbBuilder): void {
  builder.addPrismaticSection({
    x0: -2.52,
    x1: -0.82,
    halfWidth0: 1.22,
    halfWidth1: 1.12,
    lowerZ0: -0.25,
    upperZ0: -0.1,
    lowerZ1: -0.25,
    upperZ1: -0.1,
    material: "scramjetLiner",
  });
  builder.addPrismaticSection({
    x0: -2.52,
    x1: -0.82,
    halfWidth0: 1.22,
    halfWidth1: 1.12,
    lowerZ0: 0.34,
    upperZ0: 0.51,
    lowerZ1: 0.34,
    upperZ1: 0.51,
    material: "scramjetLiner",
  });
  builder.addBox([-1.67, 1.18, 0.13], [1.7, 0.15, 0.78], "scramjetShell");
  builder.addPrismaticSection({
    x0: -2.52,
    x1: -0.82,
    halfWidth0: 1.28,
    halfWidth1: 1.17,
    lowerZ0: 0.51,
    upperZ0: 0.76,
    lowerZ1: 0.51,
    upperZ1: 0.76,
    material: "scramjetShell",
  });
  builder.addPrismaticSection({
    x0: -2.45,
    x1: -0.88,
    halfWidth0: 1.02,
    halfWidth1: 0.92,
    lowerZ0: -0.05,
    upperZ0: 0.29,
    lowerZ1: -0.05,
    upperZ1: 0.29,
    material: "scramjetCompressedFlow",
  });

  // Three contained shock-train cells communicate a constant-area isolator
  // without repeated transverse frames or grille-like ribbing.
  for (let index = 0; index < 3; index += 1) {
    const x0 = -2.36 + index * 0.48;
    const fromTop = index % 2 === 0;
    builder.addShockSheet(
      [
        [x0, -0.94, fromTop ? 0.33 : -0.08],
        [x0 + 0.5, -0.9, fromTop ? -0.05 : 0.28],
        [x0 + 0.5, 0.9, fromTop ? -0.05 : 0.28],
        [x0, 0.94, fromTop ? 0.33 : -0.08],
      ],
      "scramjetShock",
    );
    builder.addTube(
      [
        [x0, -0.96, fromTop ? 0.33 : -0.08],
        [x0 + 0.5, -0.92, fromTop ? -0.05 : 0.28],
      ],
      0.01,
      "scramjetShockTrace",
      8,
    );
  }

  for (const x of [-2.5, -1.66, -0.84]) {
    builder.addPrismaticSection({
      x0: x,
      x1: x + 0.055,
      halfWidth0: 1.26,
      halfWidth1: 1.26,
      lowerZ0: 0.74,
      upperZ0: 0.82,
      lowerZ1: 0.74,
      upperZ1: 0.82,
      material: "scramjetCutEdge",
    });
    builder.addTube(
      [
        [x, -1.2, -0.25],
        [x, -1.2, 0.76],
      ],
      0.022,
      "scramjetCutEdge",
      12,
    );
  }
  builder.addTube(
    [
      [-2.52, -1.22, -0.25],
      [-0.82, -1.12, -0.25],
    ],
    0.025,
    "scramjetCutEdge",
    12,
  );
  builder.addTube(
    [
      [-2.52, -1.22, 0.76],
      [-0.82, -1.12, 0.76],
    ],
    0.025,
    "scramjetCutEdge",
    12,
  );
}

function addScramjetFuelAndFlameholding(builder: PropulsionGlbBuilder): void {
  builder.addTube(
    [
      [-1.28, -1.13, 0.72],
      [0.78, -1.05, 0.72],
    ],
    0.052,
    "scramjetFuelRail",
    16,
  );
  builder.addTube(
    [
      [-1.28, -1.13, 0.72],
      [-1.52, -1.18, 0.92],
      [-1.88, -1.18, 0.92],
    ],
    0.045,
    "scramjetFuelRail",
    14,
  );

  for (const station of [-0.82, 0.12]) {
    builder.addPrismaticSection({
      x0: station - 0.19,
      x1: station + 0.2,
      halfWidth0: 0.82,
      halfWidth1: 0.77,
      lowerZ0: 0.03,
      upperZ0: 0.14,
      lowerZ1: -0.035,
      upperZ1: 0.055,
      material: "scramjetInjector",
    });
    builder.addTube(
      [
        [station, -1.1, 0.72],
        [station, -0.82, 0.1],
      ],
      0.025,
      "scramjetFuelRail",
      12,
    );
    for (const y of [-0.62, -0.31, 0, 0.31, 0.62]) {
      builder.addTube(
        [
          [station + 0.11, y, 0.06],
          [station + 0.26, y, 0.02],
        ],
        0.016,
        "scramjetFuelRail",
        10,
      );
    }
    for (const y of [-0.38, 0.38]) {
      builder.addLoftedFlowVolume(
        [
          {
            x: station + 0.18,
            centerY: y,
            halfWidth: 0.035,
            centerZ: 0.02,
            halfHeight: 0.025,
          },
          {
            x: station + 0.34,
            centerY: y * 0.96,
            halfWidth: 0.055,
            centerZ: 0.015,
            halfHeight: 0.04,
          },
          {
            x: station + 0.5,
            centerY: y * 0.92,
            halfWidth: 0.025,
            centerZ: 0.02,
            halfHeight: 0.02,
          },
        ],
        "scramjetFlameCore",
      );
    }
  }

  // A real recessed cavity and its recovery ramp replace the former glowing
  // cage. The downstream injection stage feeds the cavity shear layer.
  builder.addPrismaticSection({
    x0: -0.42,
    x1: 0.42,
    halfWidth0: 0.9,
    halfWidth1: 0.88,
    lowerZ0: -0.48,
    upperZ0: -0.36,
    lowerZ1: -0.48,
    upperZ1: -0.36,
    material: "scramjetCavity",
  });
  builder.addBox([0, 0, -0.355], [0.82, 0.18, 0.27], "scramjetInjector");
  builder.addPrismaticSection({
    x0: -0.46,
    x1: -0.4,
    halfWidth0: 0.92,
    halfWidth1: 0.92,
    lowerZ0: -0.5,
    upperZ0: -0.19,
    lowerZ1: -0.5,
    upperZ1: -0.19,
    material: "scramjetCavity",
  });
  builder.addPrismaticSection({
    x0: 0.42,
    x1: 0.9,
    halfWidth0: 0.88,
    halfWidth1: 0.86,
    lowerZ0: -0.48,
    upperZ0: -0.36,
    lowerZ1: -0.36,
    upperZ1: -0.24,
    material: "scramjetCavity",
  });
  builder.addBox([-0.38, 0.9, -0.25], [0.1, 0.08, 0.48], "scramjetCavity");
  builder.addTube(
    [
      [-0.42, -0.91, -0.2],
      [-0.42, -0.91, -0.45],
    ],
    0.025,
    "scramjetCutEdge",
    12,
  );
  builder.addTube(
    [
      [-0.42, -0.48, -0.2],
      [-0.42, -0.48, -0.46],
    ],
    0.022,
    "scramjetCutEdge",
    12,
  );
  builder.addTube(
    [
      [-0.42, 0.48, -0.2],
      [-0.42, 0.48, -0.46],
    ],
    0.022,
    "scramjetCutEdge",
    12,
  );
}

function addScramjetCombustor(builder: PropulsionGlbBuilder): void {
  builder.addPrismaticSection({
    x0: -0.82,
    x1: 2.12,
    halfWidth0: 1.12,
    halfWidth1: 1.02,
    lowerZ0: 0.34,
    upperZ0: 0.53,
    lowerZ1: 0.44,
    upperZ1: 0.65,
    material: "scramjetLiner",
  });
  builder.addPrismaticSection({
    x0: 0.9,
    x1: 2.12,
    halfWidth0: 0.98,
    halfWidth1: 1.02,
    lowerZ0: -0.37,
    upperZ0: -0.23,
    lowerZ1: -0.46,
    upperZ1: -0.3,
    material: "scramjetHotWall",
  });
  builder.addBox([0.65, 1.12, 0.1], [2.94, 0.15, 1.05], "scramjetShell");
  builder.addPrismaticSection({
    x0: -0.82,
    x1: 2.12,
    halfWidth0: 1.17,
    halfWidth1: 1.08,
    lowerZ0: 0.53,
    upperZ0: 0.78,
    lowerZ1: 0.65,
    upperZ1: 0.86,
    material: "scramjetShell",
  });

  // Cooling ports remain attached to the liner faces and use a non-emissive
  // metal, avoiding the bead/string appearance of the previous model.
  for (let station = 0; station < 9; station += 1) {
    const x = -0.68 + station * 0.31;
    for (const y of [-0.72, -0.24, 0.24, 0.72]) {
      const z = 0.36 + ((x + 0.82) / 2.94) * 0.1;
      builder.addTube(
        [
          [x, y, z + 0.005],
          [x, y, z + 0.12],
        ],
        0.014,
        "scramjetLinerPort",
        8,
      );
    }
  }
  for (let station = 0; station < 7; station += 1) {
    const x = -0.58 + station * 0.4;
    for (const z of [-0.18, 0.02, 0.22]) {
      builder.addTube(
        [
          [x, 1.03, z],
          [x, 1.18, z],
        ],
        0.013,
        "scramjetLinerPort",
        8,
      );
    }
  }

  // Three nested lofts create a continuous cavity-anchored reaction zone.
  // The two reaction ribbons remain separated around the centreline, leaving
  // a clearly visible supersonic core rather than merging into an orange bar.
  builder.addLoftedFlowVolume(
    [
      {
        x: -0.16,
        centerY: 0,
        halfWidth: 0.36,
        centerZ: 0.025,
        halfHeight: 0.11,
      },
      {
        x: 0.28,
        centerY: 0,
        halfWidth: 0.57,
        centerZ: 0.055,
        halfHeight: 0.18,
      },
      {
        x: 1.05,
        centerY: 0,
        halfWidth: 0.68,
        centerZ: 0.1,
        halfHeight: 0.24,
      },
      {
        x: 1.8,
        centerY: 0,
        halfWidth: 0.6,
        centerZ: 0.14,
        halfHeight: 0.2,
      },
      {
        x: 2.08,
        centerY: 0,
        halfWidth: 0.38,
        centerZ: 0.17,
        halfHeight: 0.12,
      },
    ],
    "scramjetHotGas",
  );
  for (const side of [-1, 1]) {
    builder.addLoftedFlowVolume(
      [
        {
          x: -0.12,
          centerY: side * 0.31,
          halfWidth: 0.055,
          centerZ: -0.01,
          halfHeight: 0.05,
        },
        {
          x: 0.3,
          centerY: side * 0.34,
          halfWidth: 0.13,
          centerZ: 0.04,
          halfHeight: 0.1,
        },
        {
          x: 0.95,
          centerY: side * 0.37,
          halfWidth: 0.17,
          centerZ: 0.09,
          halfHeight: 0.14,
        },
        {
          x: 1.68,
          centerY: side * 0.35,
          halfWidth: 0.14,
          centerZ: 0.14,
          halfHeight: 0.12,
        },
        {
          x: 2.04,
          centerY: side * 0.29,
          halfWidth: 0.045,
          centerZ: 0.17,
          halfHeight: 0.045,
        },
      ],
      "scramjetFlameMid",
    );
    builder.addLoftedFlowVolume(
      [
        {
          x: -0.08,
          centerY: side * 0.31,
          halfWidth: 0.025,
          centerZ: 0.01,
          halfHeight: 0.025,
        },
        {
          x: 0.34,
          centerY: side * 0.34,
          halfWidth: 0.065,
          centerZ: 0.06,
          halfHeight: 0.055,
        },
        {
          x: 1.05,
          centerY: side * 0.36,
          halfWidth: 0.075,
          centerZ: 0.11,
          halfHeight: 0.065,
        },
        {
          x: 1.78,
          centerY: side * 0.33,
          halfWidth: 0.03,
          centerZ: 0.15,
          halfHeight: 0.03,
        },
      ],
      "scramjetFlameCore",
    );
  }

  // Four heavy access-frame stations replace the old repeated transverse
  // grille. They are part of the upper airframe shell, not hoops around a tube.
  for (const x of [-0.78, 0.12, 1.08, 2.02]) {
    builder.addPrismaticSection({
      x0: x,
      x1: x + 0.055,
      halfWidth0: 1.17,
      halfWidth1: 1.17,
      lowerZ0: 0.77,
      upperZ0: 0.86,
      lowerZ1: 0.77,
      upperZ1: 0.86,
      material: x > 0.5 ? "scramjetHotWall" : "scramjetCutEdge",
    });
    builder.addTube(
      [
        [x, -1.1, 0.54],
        [x, -1.08, 0.8],
      ],
      0.022,
      "scramjetCutEdge",
      12,
    );
    for (const y of [-0.72, -0.34, 0.34, 0.72]) {
      builder.addEllipsoid(
        [x + 0.028, y, 0.875],
        [0.025, 0.024, 0.017],
        "scramjetCutEdge",
        8,
        10,
      );
    }
  }
}

function addScramjetIntegratedNozzle(builder: PropulsionGlbBuilder): void {
  // The upper afterbody terminates early while the broad lower ramp carries
  // the expansion downstream. This asymmetric 2-D topology is the visual and
  // physical opposite of a symmetric horn or megaphone.
  builder.addPrismaticSection({
    x0: 2.12,
    x1: 3.48,
    halfWidth0: 1.08,
    halfWidth1: 1.18,
    lowerZ0: 0.44,
    upperZ0: 0.65,
    lowerZ1: 0.5,
    upperZ1: 0.68,
    material: "scramjetNozzle",
  });
  builder.addPrismaticSection({
    x0: 2.12,
    x1: 5.12,
    halfWidth0: 1.08,
    halfWidth1: 1.42,
    lowerZ0: -0.5,
    upperZ0: -0.31,
    lowerZ1: -1.03,
    upperZ1: -0.84,
    material: "scramjetHotWall",
  });
  builder.addPrismaticSection({
    x0: 2.18,
    x1: 5.06,
    halfWidth0: 1.02,
    halfWidth1: 1.34,
    lowerZ0: -0.3,
    upperZ0: -0.25,
    lowerZ1: -0.83,
    upperZ1: -0.78,
    material: "scramjetHotWall",
  });
  builder.addPrismaticSection({
    x0: 2.12,
    x1: 5.12,
    halfWidth0: 1.16,
    halfWidth1: 1.5,
    lowerZ0: -0.62,
    upperZ0: -0.5,
    lowerZ1: -1.15,
    upperZ1: -1.03,
    material: "scramjetShell",
  });

  // The far-side chine keeps the afterbody structurally continuous; the
  // camera-facing side remains an intentional cutaway.
  builder.addTube(
    [
      [2.12, 1.08, 0.65],
      [3.48, 1.18, 0.68],
      [5.12, 1.42, -0.12],
    ],
    0.038,
    "scramjetCutEdge",
    14,
  );
  builder.addTube(
    [
      [2.12, 1.08, -0.5],
      [3.48, 1.22, -0.74],
      [5.12, 1.42, -1.03],
    ],
    0.034,
    "scramjetCutEdge",
    14,
  );
  builder.addTube(
    [
      [2.12, -1.08, -0.5],
      [3.48, -1.22, -0.74],
      [5.12, -1.42, -1.03],
    ],
    0.034,
    "scramjetCutEdge",
    14,
  );

  // Sparse load stations follow the lower expansion ramp. They never close
  // into a rectangular exit frame.
  for (const x of [2.18, 3.12, 4.08, 5.06]) {
    const t = (x - 2.12) / 3;
    const width = 1.08 + t * 0.34;
    const bottom = -0.5 - t * 0.53;
    builder.addPrismaticSection({
      x0: x,
      x1: x + 0.05,
      halfWidth0: width + 0.07,
      halfWidth1: width + 0.07,
      lowerZ0: bottom - 0.13,
      upperZ0: bottom - 0.04,
      lowerZ1: bottom - 0.13,
      upperZ1: bottom - 0.04,
      material: x > 3 ? "scramjetHotWall" : "scramjetCutEdge",
    });
    for (const ySign of [-1, 1]) {
      builder.addEllipsoid(
        [x + 0.025, ySign * (width * 0.7), bottom - 0.015],
        [0.026, 0.025, 0.018],
        "scramjetCutEdge",
        8,
        10,
      );
    }
  }

  // One broad, shallow lower lip defines the exit. The upper boundary is a
  // free shear layer from the shortened cowl, so no trumpet mouth is formed.
  builder.addTube(
    [
      [5.12, -1.42, -0.84],
      [5.12, 1.42, -0.84],
    ],
    0.045,
    "scramjetExitEdge",
    16,
  );
  for (const ySign of [-1, 1]) {
    builder.addTube(
      [
        [5.12, ySign * 1.42, -1.03],
        [5.12, ySign * 1.42, -0.72],
      ],
      0.032,
      "scramjetExitEdge",
      12,
    );
  }

  // A short flattened ribbon begins at the lip and remains subordinate to the
  // afterbody. Its asymmetric centreline follows the lower expansion ramp.
  builder.addLoftedFlowVolume(
    [
      {
        x: 5.125,
        centerY: 0,
        halfWidth: 1.18,
        centerZ: -0.63,
        halfHeight: 0.14,
      },
      {
        x: 5.48,
        centerY: 0,
        halfWidth: 1.25,
        centerZ: -0.61,
        halfHeight: 0.15,
      },
      {
        x: 5.9,
        centerY: 0,
        halfWidth: 0.84,
        centerZ: -0.58,
        halfHeight: 0.1,
      },
      {
        x: 6.18,
        centerY: 0,
        halfWidth: 0.24,
        centerZ: -0.55,
        halfHeight: 0.035,
      },
    ],
    "scramjetExhaust",
  );
  builder.addLoftedFlowVolume(
    [
      {
        x: 5.13,
        centerY: 0,
        halfWidth: 0.78,
        centerZ: -0.62,
        halfHeight: 0.07,
      },
      {
        x: 5.48,
        centerY: 0,
        halfWidth: 0.82,
        centerZ: -0.6,
        halfHeight: 0.075,
      },
      {
        x: 5.86,
        centerY: 0,
        halfWidth: 0.54,
        centerZ: -0.58,
        halfHeight: 0.05,
      },
      {
        x: 6.12,
        centerY: 0,
        halfWidth: 0.14,
        centerZ: -0.55,
        halfHeight: 0.018,
      },
    ],
    "scramjetPlumeLayer",
  );
  builder.addLoftedFlowVolume(
    [
      {
        x: 5.135,
        centerY: 0,
        halfWidth: 0.4,
        centerZ: -0.61,
        halfHeight: 0.028,
      },
      {
        x: 5.46,
        centerY: 0,
        halfWidth: 0.44,
        centerZ: -0.6,
        halfHeight: 0.03,
      },
      {
        x: 5.8,
        centerY: 0,
        halfWidth: 0.27,
        centerZ: -0.58,
        halfHeight: 0.02,
      },
      {
        x: 6.02,
        centerY: 0,
        halfWidth: 0.05,
        centerZ: -0.55,
        halfHeight: 0.006,
      },
    ],
    "scramjetPlumeCore",
  );
}

function addScramjetInspectionCradle(builder: PropulsionGlbBuilder): void {
  // A low section fixture hugs four hard points and keeps the airframe close
  // to the deck; there are no tall paired microphone-stand legs.
  for (const y of [-1.18, 1.18]) {
    builder.addTube(
      [
        [-3.3, y, -1.3],
        [-0.2, y, -1.3],
        [3.35, y, -1.3],
      ],
      0.058,
      "scramjetMount",
      14,
    );
  }
  for (const x of [-1.72, 2.56]) {
    builder.addBox([x, 0, -1.25], [0.42, 2.62, 0.16], "scramjetMount");
    builder.addTube(
      [
        [x, -1.18, -1.28],
        [x, -1.02, -1.03],
        [x, -0.93, -0.75],
      ],
      0.064,
      "scramjetMount",
      14,
    );
    builder.addTube(
      [
        [x, 1.18, -1.28],
        [x, 1.02, -1.03],
        [x, 0.93, -0.75],
      ],
      0.064,
      "scramjetMount",
      14,
    );
    builder.addBox([x, -0.93, -0.71], [0.34, 0.22, 0.14], "scramjetCutEdge");
    builder.addBox([x, 0.93, -0.71], [0.34, 0.22, 0.14], "scramjetCutEdge");
  }
}

// The service window sits high on the far side. A camera-facing cut split
// every cylindrical layer into apparent petals and turned cooling lines into
// a brush; this orientation preserves the outer silhouette while keeping the
// liner edge visible from a three-quarter inspection view.
const LIQUID_CUT_START = 0.62 * Math.PI;
const LIQUID_CUT_END = 2.1 * Math.PI;

function addLiquidPressureVessel(
  builder: PropulsionGlbBuilder,
  options: {
    centerX: number;
    centerY: number;
    centerZ: number;
    barrelLength: number;
    radius: number;
    shellMaterial: "oxidizerSteel" | "fuelTitanium";
    fluidMaterial: "oxidizerFluid" | "fuelFluid";
  },
): void {
  const {
    centerX,
    centerY,
    centerZ,
    barrelLength,
    radius,
    shellMaterial,
    fluidMaterial,
  } = options;
  const x0 = centerX - barrelLength / 2;
  const x1 = centerX + barrelLength / 2;

  // The barrel is longitudinally sectioned. Domed closures remain intact,
  // making this read as a manufactured pressure vessel rather than a capsule.
  builder.addFrustum(centerX, barrelLength, radius, radius, shellMaterial, {
    center: [0, centerY, centerZ],
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 132,
  });
  builder.addEllipsoid(
    [x0, centerY, centerZ],
    [0.34, radius, radius],
    shellMaterial,
    30,
    72,
  );
  builder.addEllipsoid(
    [x1, centerY, centerZ],
    [0.34, radius, radius],
    shellMaterial,
    30,
    72,
  );

  builder.addFrustum(
    centerX,
    barrelLength - 0.18,
    radius * 0.67,
    radius * 0.67,
    fluidMaterial,
    {
      center: [0, centerY, centerZ],
      capStart: true,
      capEnd: true,
      segments: 96,
    },
  );

  // Slosh baffles, cut-edge longerons and real weld/load seams are all
  // attached to the vessel; no decorative floating hoops are used.
  for (const station of [-0.28, 0.28]) {
    builder.addAnnularRing(
      centerX + station * barrelLength,
      0.038,
      radius * 0.18,
      radius * 0.7,
      "darkMetal",
      {
        center: [0, centerY, centerZ],
      },
    );
    for (const angle of [0, Math.PI / 2]) {
      builder.addBox(
        [centerX + station * barrelLength, centerY, centerZ],
        [0.04, radius * 1.22, 0.035],
        "darkMetal",
        angle,
      );
    }
  }
  for (const x of [x0 + 0.02, centerX, x1 - 0.02]) {
    builder.addFrustum(x, 0.065, radius * 1.012, radius * 1.012, "steel", {
      center: [0, centerY, centerZ],
      angleStart: LIQUID_CUT_START,
      angleEnd: LIQUID_CUT_END,
      segments: 108,
    });
  }
  builder.addFrustum(
    centerX + barrelLength * 0.19,
    0.2,
    radius * 1.018,
    radius * 1.018,
    shellMaterial === "oxidizerSteel"
      ? "liquidOxidizerIdentification"
      : "liquidFuelIdentification",
    {
      center: [0, centerY, centerZ],
      angleStart: LIQUID_CUT_START,
      angleEnd: LIQUID_CUT_END,
      segments: 96,
    },
  );
  for (const angle of [LIQUID_CUT_START, LIQUID_CUT_END]) {
    builder.addTube(
      [
        [
          x0,
          centerY + Math.cos(angle) * radius,
          centerZ + Math.sin(angle) * radius,
        ],
        [
          x1,
          centerY + Math.cos(angle) * radius,
          centerZ + Math.sin(angle) * radius,
        ],
      ],
      0.024,
      "steel",
      12,
    );
  }

  // Outlet sump, fill/drain boss and two instrument/pressurisation bosses.
  builder.addFrustum(x1 + 0.2, 0.4, radius * 0.28, 0.13, shellMaterial, {
    center: [0, centerY, centerZ],
    capEnd: true,
    segments: 48,
  });
  builder.addFrustum(
    x1 + 0.39,
    0.075,
    radius * 0.135,
    radius * 0.135,
    shellMaterial === "oxidizerSteel"
      ? "liquidOxidizerIdentification"
      : "liquidFuelIdentification",
    {
      center: [0, centerY, centerZ],
      capStart: true,
      capEnd: true,
      segments: 32,
    },
  );
  builder.addFrustum(x0 - 0.23, 0.22, 0.12, 0.12, "steel", {
    center: [0, centerY - radius * 0.42, centerZ + radius * 0.6],
    capStart: true,
    capEnd: true,
    segments: 28,
  });
  for (const z of [radius * 0.44, radius * 0.7]) {
    builder.addFrustum(centerX - 0.16, 0.16, 0.07, 0.07, "steel", {
      center: [0, centerY + radius * 0.72, centerZ + z],
      capStart: true,
      capEnd: true,
      segments: 24,
    });
  }
}

function addLiquidTankCradles(builder: PropulsionGlbBuilder): void {
  // One disciplined rack carries both parallel vessels. The longitudinal
  // rails and paired saddles expose a believable load path without the old
  // forest of independent legs.
  for (const y of [-1.12, 1.12]) {
    builder.addTube(
      [
        [-5.72, y, -1.42],
        [-4.15, y, -1.42],
        [-2.58, y, -1.42],
      ],
      0.065,
      "darkMetal",
      14,
    );
  }
  for (const x of [-5.18, -3.35]) {
    builder.addTube(
      [
        [x, -1.18, -1.42],
        [x, 1.18, -1.42],
      ],
      0.058,
      "steel",
      14,
    );
    for (const [y, z] of [
      [-0.69, -0.18],
      [0.66, 0.43],
    ] as const) {
      builder.addFrustum(x, 0.15, 0.62, 0.62, "darkMetal", {
        center: [0, y, z],
        angleStart: Math.PI,
        angleEnd: 2 * Math.PI,
        segments: 68,
      });
      builder.addTube(
        [
          [x, y - 0.5, z - 0.22],
          [x, y - 0.62, -1.4],
        ],
        0.052,
        "darkMetal",
        12,
      );
      builder.addTube(
        [
          [x, y + 0.5, z - 0.22],
          [x, y + 0.62, -1.4],
        ],
        0.052,
        "darkMetal",
        12,
      );
    }
  }
}

function addLiquidValve(
  builder: PropulsionGlbBuilder,
  center: Vec3,
  material: "liquidOxidizerIdentification" | "liquidFuelIdentification",
  rollRad: number,
): void {
  builder.addEllipsoid(center, [0.18, 0.16, 0.16], "turbopumpNickel", 18, 36);
  builder.addFrustum(center[0], 0.16, 0.12, 0.12, material, {
    center: [0, center[1], center[2]],
    capStart: true,
    capEnd: true,
    segments: 28,
  });
  builder.addBox(
    [center[0], center[1], center[2] + 0.22],
    [0.07, 0.33, 0.04],
    "lightMetal",
    rollRad,
  );
  builder.addTube(
    [
      [center[0], center[1], center[2] + 0.1],
      [center[0], center[1], center[2] + 0.31],
    ],
    0.028,
    "steel",
    10,
  );
}

function addLiquidFeedCircuits(builder: PropulsionGlbBuilder): void {
  const oxidizerLine: Vec3[] = [
    [-2.62, -0.69, -0.18],
    [-2.36, -0.82, -0.46],
    [-1.86, -0.8, -0.66],
    [-1.45, -0.72, -0.61],
    [-0.52, -0.5, -0.29],
  ];
  const fuelLine: Vec3[] = [
    [-2.62, 0.66, 0.43],
    [-2.25, 0.38, 0.68],
    [-1.5, -0.12, 0.72],
    [-0.82, -0.5, 0.62],
    [-0.3, -0.44, 0.64],
  ];
  builder.addTube(oxidizerLine, 0.072, "feedOxidizer", 24);
  builder.addTube(fuelLine, 0.06, "feedFuel", 24);

  // Flexible bellows and paired shutoff/control valves preserve the identity
  // of both circuits all the way from tank sump to turbopump inlet.
  for (const x of [-2.16, -1.98, -1.8]) {
    builder.addFrustum(x, 0.05, 0.112, 0.112, "steel", {
      center: [0, -0.8, -0.61],
      segments: 32,
    });
  }
  for (const x of [-1.72, -1.54, -1.36]) {
    builder.addFrustum(x, 0.046, 0.096, 0.096, "fuelTitanium", {
      center: [0, -0.26, 0.7],
      segments: 32,
    });
  }
  addLiquidValve(
    builder,
    [-1.82, -0.72, -0.64],
    "liquidOxidizerIdentification",
    0.18,
  );
  addLiquidValve(
    builder,
    [-1.12, -0.38, 0.67],
    "liquidFuelIdentification",
    -0.2,
  );

  // Short identification sleeves and machined bellows carry circuit identity
  // locally; the pressure lines themselves remain dark metallic hardware.
  for (const [x, y, z, material] of [
    [-2.32, -0.81, -0.49, "liquidOxidizerIdentification"],
    [-1.43, -0.72, -0.61, "liquidOxidizerIdentification"],
    [-2.24, 0.36, 0.67, "liquidFuelIdentification"],
    [-1.42, -0.18, 0.72, "liquidFuelIdentification"],
  ] as const) {
    builder.addFrustum(x, 0.09, 0.095, 0.095, material, {
      center: [0, y, z],
      capStart: true,
      capEnd: true,
      segments: 30,
    });
  }

  for (const [x, y, z, material] of [
    [-2.22, -0.74, -0.69, "feedOxidizer"],
    [-1.12, -0.68, -0.51, "feedOxidizer"],
    [-2.1, 0.16, 0.68, "feedFuel"],
    [-1.14, -0.34, 0.65, "feedFuel"],
    [-0.38, -0.46, 0.62, "feedFuel"],
  ] as const) {
    builder.addBox([x, y, z], [0.1, 0.26, 0.052], material);
  }
}

function addLiquidServiceBayFrame(builder: PropulsionGlbBuilder): void {
  for (const y of [-1.05, 1.05]) {
    builder.addTube(
      [
        [-2.36, y, -1.48],
        [-0.62, y, -1.48],
        [1.18, y, -1.48],
      ],
      0.062,
      "darkMetal",
      14,
    );
  }
  for (const x of [-2.24, 1.08]) {
    builder.addTube(
      [
        [x, -1.05, -1.48],
        [x, -1.05, 0.82],
        [x, 1.05, 0.82],
        [x, 1.05, -1.48],
      ],
      0.062,
      "darkMetal",
      14,
    );
    builder.addTube(
      [
        [x, -1.05, -1.48],
        [x, -1.05, -0.4],
        [x, 1.05, 0.82],
      ],
      0.046,
      "steel",
      12,
    );
  }
  for (const [x, y, z] of [
    [-2.22, -0.78, -0.68],
    [-1.18, -0.68, -0.52],
    [-2.12, 0.18, 0.68],
    [-1.12, -0.34, 0.66],
  ] as const) {
    const railY = y < 0 ? -1.05 : 1.05;
    builder.addTube(
      [
        [x, railY, z],
        [x, y, z],
      ],
      0.042,
      "darkMetal",
      12,
    );
    builder.addBox([x, y, z], [0.1, 0.17, 0.1], "steel");
  }
}

function addLiquidTurbopump(builder: PropulsionGlbBuilder): void {
  // Two pump volutes flank a compact turbine/bearing shaft. Their discharge
  // manifolds remain separately traceable into the injector manifolds.
  builder.addEllipsoid(
    [-0.08, -0.4, -0.23],
    [0.5, 0.47, 0.47],
    "turbopumpNickel",
    30,
    72,
  );
  builder.addEllipsoid(
    [0.12, -0.3, 0.58],
    [0.44, 0.41, 0.4],
    "turbopumpNickel",
    28,
    68,
  );
  builder.addFrustum(0.55, 0.86, 0.37, 0.34, "turbopumpNickel", {
    center: [0, 0.12, 0.16],
    capStart: true,
    capEnd: true,
    segments: 80,
  });
  for (const x of [0.18, 0.52, 0.86]) {
    builder.addFrustum(x, 0.065, 0.385, 0.385, "darkMetal", {
      center: [0, 0.12, 0.16],
      segments: 48,
    });
  }
  builder.addFrustum(-0.08, 0.76, 0.37, 0.43, "turbopumpNickel", {
    center: [0, -0.4, -0.23],
    capStart: true,
    capEnd: true,
    segments: 80,
  });
  builder.addFrustum(0.12, 0.66, 0.33, 0.38, "turbopumpNickel", {
    center: [0, -0.3, 0.58],
    capStart: true,
    capEnd: true,
    segments: 76,
  });
  for (const [x, y, z, radius] of [
    [-0.47, -0.4, -0.23, 0.48],
    [0.45, -0.3, 0.58, 0.42],
  ] as const) {
    for (let bolt = 0; bolt < 12; bolt += 1) {
      const angle = (Math.PI * 2 * bolt) / 12;
      builder.addFrustum(x, 0.095, 0.022, 0.022, "lightMetal", {
        center: [0, y + Math.cos(angle) * radius, z + Math.sin(angle) * radius],
        capStart: true,
        capEnd: true,
        segments: 10,
      });
    }
  }
  for (let bolt = 0; bolt < 16; bolt += 1) {
    const angle = (Math.PI * 2 * bolt) / 16;
    builder.addFrustum(0.98, 0.12, 0.03, 0.03, "lightMetal", {
      center: [0, 0.12 + Math.cos(angle) * 0.46, 0.16 + Math.sin(angle) * 0.46],
      capStart: true,
      capEnd: true,
      segments: 12,
    });
  }

  // Two visible couplings feed the darker turbine/shaft body without merging
  // the pump silhouettes into one grey lump.
  builder.addTube(
    [
      [0.18, -0.4, -0.23],
      [0.42, -0.16, -0.03],
      [0.58, 0.02, 0.1],
    ],
    0.065,
    "steel",
    18,
  );
  builder.addTube(
    [
      [0.34, -0.3, 0.58],
      [0.48, -0.08, 0.41],
      [0.62, 0.04, 0.27],
    ],
    0.058,
    "steel",
    18,
  );

  builder.addTube(
    [
      [0.28, -0.56, -0.2],
      [0.72, -0.7, -0.14],
      [1.08, -0.54, -0.05],
      [1.3, -0.34, 0],
    ],
    0.078,
    "feedOxidizer",
    22,
  );
  builder.addTube(
    [
      [0.36, -0.42, 0.6],
      [0.72, -0.5, 0.52],
      [1.08, -0.38, 0.36],
      [1.4, -0.2, 0.23],
    ],
    0.062,
    "feedFuel",
    22,
  );
  builder.addTube(
    [
      [0.76, 0.03, 0.53],
      [1.02, -0.28, 0.72],
      [1.5, -0.4, 0.64],
    ],
    0.045,
    "phenolicHeat",
    14,
  );

  builder.addBox([0.08, 0, -0.84], [1.62, 1.48, 0.14], "darkMetal");
  for (const y of [-0.62, 0.62]) {
    builder.addTube(
      [
        [-0.48, y, -0.84],
        [-0.22, y * 0.66, -0.4],
      ],
      0.062,
      "steel",
      12,
    );
  }
}

function addLiquidInjectorAndChamber(builder: PropulsionGlbBuilder): void {
  // Separate annular manifolds terminate both feed circuits at a drilled
  // injector plate, followed by liner, cooling jacket and confined flame.
  builder.addFrustum(1.42, 0.12, 0.67, 0.67, "injectorNickel", {
    capStart: true,
    capEnd: true,
    segments: 96,
  });
  builder.addAnnularRing(1.34, 0.18, 0.17, 0.72, "injectorNickel");
  builder.addAnnularRing(1.18, 0.11, 0.28, 0.79, "feedOxidizer");
  builder.addAnnularRing(1.48, 0.1, 0.32, 0.77, "feedFuel");
  for (let ring = 0; ring < 3; ring += 1) {
    const radius = 0.18 + ring * 0.17;
    const count = 10 + ring * 8;
    for (let element = 0; element < count; element += 1) {
      const angle = (Math.PI * 2 * element) / count + ring * 0.09;
      builder.addFrustum(1.46, 0.13, 0.026, 0.019, "liquidThroatCeramic", {
        center: [0, Math.cos(angle) * radius, Math.sin(angle) * radius],
        capStart: true,
        capEnd: true,
        segments: 12,
      });
    }
  }

  builder.addFrustum(2.1, 1.18, 0.7, 0.65, "liquidChamberNickel", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 120,
  });
  builder.addFrustum(2.1, 1.08, 0.57, 0.53, "liquidCoolingCopper", {
    angleStart: LIQUID_CUT_START + 0.035,
    angleEnd: LIQUID_CUT_END - 0.035,
    segments: 112,
  });
  builder.addFrustum(2.12, 0.94, 0.34, 0.3, "combustionAmber", {
    capStart: true,
    capEnd: false,
    segments: 72,
  });
  builder.addFrustum(2.93, 0.62, 0.65, 0.24, "liquidHeatStain", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 112,
  });
  builder.addFrustum(2.91, 0.56, 0.52, 0.18, "liquidCoolingCopper", {
    angleStart: LIQUID_CUT_START + 0.035,
    angleEnd: LIQUID_CUT_END - 0.035,
    segments: 108,
  });
  builder.addAnnularRing(1.57, 0.12, 0.42, 0.82, "injectorNickel");
  builder.addAnnularRing(3.14, 0.11, 0.19, 0.42, "liquidHeatStain");
  builder.addAnnularRing(3.24, 0.16, 0.14, 0.37, "liquidThroatCeramic");

  for (let channel = 0; channel < 12; channel += 1) {
    const angle =
      LIQUID_CUT_START +
      0.14 +
      ((LIQUID_CUT_END - LIQUID_CUT_START - 0.28) * channel) / 11;
    builder.addTube(
      [
        [1.57, Math.cos(angle) * 0.703, Math.sin(angle) * 0.703],
        [2.42, Math.cos(angle) * 0.667, Math.sin(angle) * 0.667],
        [2.92, Math.cos(angle) * 0.447, Math.sin(angle) * 0.447],
        [3.22, Math.cos(angle) * 0.252, Math.sin(angle) * 0.252],
      ],
      0.01,
      "liquidCoolingCopper",
      8,
    );
  }
  for (const x of [1.72, 2.08, 2.44, 2.72]) {
    builder.addFrustum(x, 0.04, 0.715, 0.715, "injectorNickel", {
      angleStart: LIQUID_CUT_START,
      angleEnd: LIQUID_CUT_END,
      segments: 96,
    });
  }
}

function addLiquidBellNozzle(builder: PropulsionGlbBuilder): void {
  const bellStartX = 3.18;
  const bellLength = 2.5;
  const bellCenter = bellStartX + bellLength / 2;
  const outerRadius = (t: number): number =>
    0.28 + (1.03 - 0.28) * (0.16 * t + 0.84 * Math.pow(t, 0.56));

  builder.addBellNozzle(
    bellCenter,
    bellLength,
    0.28,
    1.03,
    "liquidChamberNickel",
    {
      angleStart: LIQUID_CUT_START,
      angleEnd: LIQUID_CUT_END,
      axialSegments: 46,
      radialSegments: 128,
    },
  );
  builder.addBellNozzle(
    bellCenter - 0.03,
    bellLength - 0.12,
    0.215,
    0.88,
    "phenolicHeat",
    {
      angleStart: LIQUID_CUT_START + 0.045,
      angleEnd: LIQUID_CUT_END - 0.045,
      axialSegments: 44,
      radialSegments: 120,
    },
  );
  builder.addBellNozzle(
    bellCenter + 0.05,
    bellLength - 0.24,
    0.18,
    0.74,
    "liquidThroatCeramic",
    {
      angleStart: LIQUID_CUT_START + 0.08,
      angleEnd: LIQUID_CUT_END - 0.08,
      axialSegments: 42,
      radialSegments: 116,
    },
  );

  // Restrained embedded channel witness lines show regenerative routing
  // without turning the nozzle into a wire-brush cage.
  for (let channel = 0; channel < 10; channel += 1) {
    const angle =
      LIQUID_CUT_START +
      0.18 +
      ((LIQUID_CUT_END - LIQUID_CUT_START - 0.36) * channel) / 9;
    const points: Vec3[] = [];
    for (let station = 0; station <= 9; station += 1) {
      const t = (station / 9) * 0.94;
      const radius = outerRadius(t) + 0.008;
      points.push([
        bellStartX + bellLength * t,
        Math.cos(angle) * radius,
        Math.sin(angle) * radius,
      ]);
    }
    builder.addTube(points, 0.009, "liquidCoolingCopper", 8);
  }
  builder.addFrustum(3.28, 0.11, 0.35, 0.35, "liquidThroatCeramic", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 112,
  });
  builder.addFrustum(5.68, 0.095, 1.035, 1.035, "liquidChamberNickel", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 128,
  });
  builder.addFrustum(3.43, 0.08, 0.32, 0.32, "liquidCoolingCopper", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 112,
  });
  builder.addFrustum(5.53, 0.075, 0.995, 0.995, "liquidCoolingCopper", {
    angleStart: LIQUID_CUT_START,
    angleEnd: LIQUID_CUT_END,
    segments: 124,
  });

  for (let bolt = 0; bolt < 16; bolt += 1) {
    const angle =
      LIQUID_CUT_START + ((LIQUID_CUT_END - LIQUID_CUT_START) * bolt) / 15;
    builder.addFrustum(3.17, 0.14, 0.028, 0.028, "lightMetal", {
      center: [0, Math.cos(angle) * 0.44, Math.sin(angle) * 0.44],
      capStart: true,
      capEnd: true,
      segments: 12,
    });
  }

  // Layered exhaust begins exactly at the exit plane. A broad translucent
  // envelope and compact pale core taper together instead of reading as a
  // detached orange disc.
  builder.addBellNozzle(6.12, 0.88, 0.72, 0.24, "plume", {
    axialSegments: 20,
    radialSegments: 72,
  });
  builder.addBellNozzle(6.05, 0.72, 0.31, 0.075, "flame", {
    axialSegments: 18,
    radialSegments: 64,
  });
}

function addLiquidEngineMount(builder: PropulsionGlbBuilder): void {
  builder.addBox([1.48, 0, -1.34], [0.22, 1.86, 0.18], "darkMetal");
  for (const y of [-0.78, 0.78]) {
    builder.addTube(
      [
        [1.48, y, -1.32],
        [1.48, y * 0.72, -0.72],
        [1.55, y * 0.62, -0.2],
      ],
      0.07,
      "steel",
      14,
    );
    builder.addTube(
      [
        [0.72, y, -1.74],
        [1.42, y * 0.72, -1.25],
        [1.55, y * 0.62, -0.2],
      ],
      0.055,
      "darkMetal",
      12,
    );
  }

  // The bell is carried by a lower semicircular cradle and triangulated
  // gussets instead of the previous plain support block.
  builder.addFrustum(4.58, 0.2, 0.82, 0.82, "darkMetal", {
    angleStart: Math.PI,
    angleEnd: 2 * Math.PI,
    segments: 88,
  });
  builder.addBox([4.58, 0, -1.67], [0.44, 1.72, 0.14], "darkMetal");
  for (const y of [-0.72, 0.72]) {
    builder.addTube(
      [
        [4.58, y, -1.62],
        [4.58, y * 0.72, -1.18],
        [4.58, y * 0.48, -0.68],
      ],
      0.065,
      "darkMetal",
      14,
    );
    builder.addTube(
      [
        [4.08, y, -1.77],
        [4.56, y * 0.7, -1.55],
        [4.58, y * 0.48, -0.68],
      ],
      0.05,
      "steel",
      12,
    );
  }
}

function buildLiquid(builder: PropulsionGlbBuilder): void {
  addLiquidPressureVessel(builder, {
    centerX: -4.16,
    centerY: -0.69,
    centerZ: -0.18,
    barrelLength: 2.48,
    radius: 0.58,
    shellMaterial: "oxidizerSteel",
    fluidMaterial: "oxidizerFluid",
  });
  addLiquidPressureVessel(builder, {
    centerX: -4.12,
    centerY: 0.66,
    centerZ: 0.43,
    barrelLength: 2.36,
    radius: 0.54,
    shellMaterial: "fuelTitanium",
    fluidMaterial: "fuelFluid",
  });
  addLiquidTankCradles(builder);
  addLiquidFeedCircuits(builder);
  addLiquidServiceBayFrame(builder);
  addLiquidTurbopump(builder);
  addLiquidInjectorAndChamber(builder);
  addLiquidBellNozzle(builder);
  addLiquidEngineMount(builder);
}

function addSolidCaseAndLiner(builder: PropulsionGlbBuilder): void {
  const cutStart = 1.12 * Math.PI;
  const cutEnd = 2.5 * Math.PI;
  builder.addFrustum(-0.72, 9.75, 1.2, 1.17, "caseComposite", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 156,
  });
  builder.addFrustum(-0.72, 9.56, 1.09, 1.065, "rubber", {
    angleStart: cutStart - 0.015,
    angleEnd: cutEnd + 0.015,
    segments: 156,
  });

  for (const x of [-5.42, -4.18, -0.72, 2.75, 4.02]) {
    builder.addFrustum(x, 0.115, 1.205, 1.205, "darkMetal", {
      angleStart: cutStart,
      angleEnd: cutEnd,
      segments: 96,
    });
  }

  for (const angle of [cutStart, cutEnd]) {
    const y = Math.cos(angle) * 1.205;
    const z = Math.sin(angle) * 1.205;
    builder.addTube(
      [
        [-5.48, y, z],
        [-0.72, y * 0.985, z * 0.985],
        [4.08, y * 0.97, z * 0.97],
      ],
      0.038,
      "steel",
      12,
    );
  }

  for (let station = 0; station < 22; station += 1) {
    const x = -5.05 + station * 0.42;
    const z = 0.35 + (station % 2) * 0.17;
    builder.addBox(
      [x, -1.185, z],
      [0.2, 0.025, 0.018],
      station % 3 === 0 ? "steel" : "darkMetal",
      station % 2 === 0 ? 0.24 : -0.24,
    );
  }

  builder.addTube(
    [
      [-5.35, -1.23, 0.55],
      [-2.1, -1.24, 0.6],
      [1.35, -1.2, 0.56],
      [3.62, -1.12, 0.42],
    ],
    0.035,
    "copper",
    12,
  );
  for (const x of [-4.5, -1.72, 1.08, 3.35]) {
    builder.addBox([x, -1.23, 0.57], [0.18, 0.14, 0.16], "darkMetal");
    builder.addFrustum(x, 0.13, 0.055, 0.055, "steel", {
      center: [0, -1.31, 0.57],
      capStart: true,
      capEnd: true,
      segments: 24,
    });
  }
}

function addSolidSegmentedGrain(builder: PropulsionGlbBuilder): void {
  const cutStart = 1.06 * Math.PI;
  const cutEnd = 2.54 * Math.PI;
  const segmentCenters = [-4.48, -2.78, -1.08, 0.62, 2.32];
  for (const [index, x] of segmentCenters.entries()) {
    builder.addStarGrainSegment(
      x,
      1.56,
      0.94 - index * 0.006,
      0.22 + index * 0.006,
      0.61 - index * 0.008,
      7,
      index % 2 === 0 ? "propellantOchre" : "propellantOchreDark",
      {
        angleStart: cutStart,
        angleEnd: cutEnd,
        angularSegments: 196,
        phaseRad: 0,
      },
    );

    // Dry highlights along the far-side star crests keep the port readable as
    // a deep axial cavity without relying on emissive orange.
    for (const lobe of [-2, -1, 0, 1]) {
      const angle = (Math.PI * 2 * lobe) / 7;
      const radius = 0.585 - index * 0.006;
      builder.addTube(
        [
          [x - 0.69, Math.cos(angle) * radius, Math.sin(angle) * radius],
          [x + 0.69, Math.cos(angle) * radius, Math.sin(angle) * radius],
        ],
        0.012,
        "propellantCutFace",
        8,
      );
    }
  }

  for (const x of [-3.63, -1.93, -0.23, 1.47]) {
    builder.addStarGrainSegment(x, 0.065, 0.95, 0.22, 0.61, 7, "rubber", {
      angleStart: cutStart,
      angleEnd: cutEnd,
      angularSegments: 168,
    });
  }

  // The aft face is deliberately stepped out of the closure so the operator
  // sees the seven-point bore as a deep axial feature in the default frame.
  builder.addStarGrainSegment(
    3.115,
    0.055,
    0.918,
    0.27,
    0.66,
    7,
    "propellantCutFace",
    {
      angularSegments: 224,
    },
  );

  for (let station = 0; station < 28; station += 1) {
    const x = -5.08 + station * 0.3;
    for (const angle of [1.075 * Math.PI, 2.525 * Math.PI]) {
      const radius = 0.72 + (station % 3) * 0.055;
      builder.addBox(
        [x, Math.cos(angle) * radius, Math.sin(angle) * radius],
        [0.045, 0.06, 0.11],
        station % 4 === 0 ? "ablative" : "propellantOchre",
        angle,
      );
    }
  }
}

function addSolidForwardIgniter(builder: PropulsionGlbBuilder): void {
  const cutStart = 1.12 * Math.PI;
  const cutEnd = 2.5 * Math.PI;
  builder.addFrustum(-5.72, 0.62, 1.17, 0.67, "darkMetal", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 96,
  });
  builder.addAnnularRing(-5.45, 0.13, 0.34, 1.15, "steel");
  builder.addFrustum(-5.92, 0.34, 0.43, 0.32, "caseComposite", {
    capStart: true,
    capEnd: true,
    segments: 72,
  });
  builder.addFrustum(-5.38, 0.9, 0.19, 0.13, "igniterCeramic", {
    capStart: true,
    capEnd: true,
    segments: 48,
  });
  builder.addAnnularRing(-5.7, 0.08, 0.19, 0.31, "graphite");
  builder.addTube(
    [
      [-6.16, -0.08, 0.42],
      [-5.86, -0.12, 0.27],
      [-5.52, -0.1, 0.14],
    ],
    0.026,
    "copper",
    12,
  );

  for (let bolt = 0; bolt < 14; bolt += 1) {
    const angle = (Math.PI * 2 * bolt) / 14;
    builder.addFrustum(-5.48, 0.15, 0.045, 0.045, "steel", {
      center: [0, Math.cos(angle) * 0.93, Math.sin(angle) * 0.93],
      capStart: true,
      capEnd: true,
      segments: 18,
    });
  }

  for (let jet = 0; jet < 7; jet += 1) {
    const angle = (Math.PI * 2 * jet) / 7;
    builder.addTube(
      [
        [-5.03, 0, 0],
        [-4.68, Math.cos(angle) * 0.18, Math.sin(angle) * 0.18],
        [-4.2, Math.cos(angle) * 0.22, Math.sin(angle) * 0.22],
      ],
      0.025,
      jet % 2 === 0 ? "flame" : "hot",
      10,
    );
  }
}

function addSolidCombustionFlow(builder: PropulsionGlbBuilder): void {
  builder.addTube(
    [
      [-4.08, -0.025, 0.01],
      [-1.7, 0.018, 0.035],
      [0.62, -0.014, 0.018],
      [3.16, 0.012, 0],
    ],
    0.014,
    "combustionAmber",
    10,
  );
}

function addSolidAftNozzle(builder: PropulsionGlbBuilder): void {
  const cutStart = 1.12 * Math.PI;
  const cutEnd = 2.5 * Math.PI;

  // One compact bolted load flange carries the convergent stack while leaving
  // the seven-lobed aft grain face visible from the default camera.
  builder.addFrustum(3.27, 0.18, 1.11, 1.11, "nozzleSteel", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 108,
  });
  builder.addFrustum(3.56, 0.66, 1.075, 0.57, "nozzleSteel", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 108,
  });
  builder.addFrustum(3.73, 0.7, 0.7, 0.275, "ablative", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 96,
  });
  builder.addFrustum(4.04, 0.34, 0.34, 0.215, "phenolicHeat", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 96,
  });
  builder.addFrustum(4.22, 0.28, 0.29, 0.205, "graphite", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 96,
  });
  builder.addAnnularRing(4.31, 0.13, 0.175, 0.405, "graphite");

  const bellStartX = 4.28;
  const bellLength = 1.72;
  const bellExitX = bellStartX + bellLength;
  const outerRadius = (t: number): number =>
    0.255 + (0.82 - 0.255) * (0.12 * t + 0.88 * Math.pow(t, 0.52));
  const linerInnerRadius = (t: number): number =>
    0.195 + (0.59 - 0.195) * (0.2 * t + 0.8 * Math.pow(t, 0.58));

  builder.addBellNozzle(5.14, bellLength, 0.255, 0.82, "nozzleSteel", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    axialSegments: 38,
    radialSegments: 120,
  });
  builder.addBellNozzle(5.05, 1.5, 0.195, 0.59, "ablative", {
    angleStart: cutStart + 0.045,
    angleEnd: cutEnd - 0.045,
    axialSegments: 36,
    radialSegments: 116,
  });

  // Exposed cut edges show the physical stack directly: satin steel outside,
  // dry phenolic inside, and a heat-darkened transition near the throat.
  for (const angle of [cutStart, cutEnd]) {
    for (let station = 0; station < 10; station += 1) {
      const t0 = station / 10;
      const t1 = (station + 1) / 10;
      const point = (t: number, radius: number): Vec3 => [
        bellStartX + bellLength * t,
        Math.cos(angle) * radius,
        Math.sin(angle) * radius,
      ];
      const outer0 = outerRadius(t0);
      const outer1 = outerRadius(t1);
      const shellInner0 = outer0 - 0.075;
      const shellInner1 = outer1 - 0.075;
      const liner0 = linerInnerRadius(t0);
      const liner1 = linerInnerRadius(t1);
      builder.addShockSheet(
        [
          point(t0, outer0),
          point(t1, outer1),
          point(t1, shellInner1),
          point(t0, shellInner0),
        ],
        "nozzleSteel",
      );
      builder.addShockSheet(
        [
          point(t0, shellInner0 - 0.01),
          point(t1, shellInner1 - 0.01),
          point(t1, liner1),
          point(t0, liner0),
        ],
        station < 3 ? "phenolicHeat" : "ablative",
      );
    }
  }

  // Two restrained external longerons add load-path scale without reviving
  // the old repetitive ring/funnel language.
  for (const angle of [cutStart + 0.28, cutEnd - 0.28]) {
    const stiffener: Vec3[] = [];
    for (let station = 0; station <= 6; station += 1) {
      const t = station / 6;
      const radius = outerRadius(t) + 0.027;
      stiffener.push([
        bellStartX + bellLength * t,
        Math.cos(angle) * radius,
        Math.sin(angle) * radius,
      ]);
    }
    builder.addTube(stiffener, 0.016, "steel", 12);
  }
  builder.addFrustum(bellExitX, 0.095, 0.825, 0.825, "nozzleSteel", {
    angleStart: cutStart,
    angleEnd: cutEnd,
    segments: 120,
  });

  for (let bolt = 0; bolt < 12; bolt += 1) {
    const angle = cutStart + ((cutEnd - cutStart) * bolt) / 11;
    builder.addFrustum(3.28, 0.14, 0.038, 0.038, "lightMetal", {
      center: [0, Math.cos(angle) * 0.96, Math.sin(angle) * 0.96],
      capStart: true,
      capEnd: true,
      segments: 16,
    });
  }

  builder.addBellNozzle(6.46, 0.72, 0.085, 0.24, "plume");
  builder.addBellNozzle(6.15, 0.24, 0.06, 0.13, "flame");
}

function buildSolid(builder: PropulsionGlbBuilder): void {
  addSolidCaseAndLiner(builder);
  addSolidSegmentedGrain(builder);
  addSolidForwardIgniter(builder);
  addSolidCombustionFlow(builder);
  addSolidAftNozzle(builder);
}

const HYBRID_CUT_START = 1.14 * Math.PI;
const HYBRID_CUT_END = 2.7 * Math.PI;
const HYBRID_NOZZLE_CUT_START = 1.05 * Math.PI;
const HYBRID_NOZZLE_CUT_END = 2.88 * Math.PI;

function hybridPortRadius(angle: number): number {
  const lobe = 0.5 + 0.5 * Math.cos(5 * (angle + 0.18));
  return 0.285 + (0.485 - 0.285) * Math.pow(lobe, 1.72);
}

function addHybridOxidizerVessel(builder: PropulsionGlbBuilder): void {
  const centerX = -5.05;
  const barrelLength = 1.9;
  const radius = 0.82;
  const x0 = centerX - barrelLength / 2;
  const x1 = centerX + barrelLength / 2;

  builder.addFrustum(
    centerX,
    barrelLength,
    radius,
    radius,
    "hybridOxidizerSteel",
    {
      angleStart: HYBRID_CUT_START,
      angleEnd: HYBRID_CUT_END,
      segments: 136,
    },
  );
  builder.addEllipsoid(
    [x0, 0, 0],
    [0.34, radius, radius],
    "hybridOxidizerSteel",
    30,
    72,
  );
  builder.addEllipsoid(
    [x1, 0, 0],
    [0.34, radius, radius],
    "hybridOxidizerSteel",
    30,
    72,
  );
  builder.addFrustum(
    centerX,
    barrelLength - 0.2,
    radius * 0.68,
    radius * 0.68,
    "hybridOxidizerFluid",
    {
      capStart: true,
      capEnd: true,
      segments: 96,
    },
  );

  // Load seams and the cut edges touch the vessel skin. The internal baffles
  // are attached to the barrel instead of reading as floating hoops.
  for (const x of [x0 + 0.04, centerX, x1 - 0.04]) {
    builder.addFrustum(x, 0.06, radius * 1.012, radius * 1.012, "steel", {
      angleStart: HYBRID_CUT_START,
      angleEnd: HYBRID_CUT_END,
      segments: 108,
    });
  }
  for (const station of [-0.3, 0.28]) {
    const x = centerX + station * barrelLength;
    builder.addAnnularRing(x, 0.035, 0.13, radius * 0.69, "hybridStructure");
    for (const roll of [0, Math.PI / 2]) {
      builder.addBox(
        [x, 0, 0],
        [0.036, radius * 1.18, 0.03],
        "hybridStructure",
        roll,
      );
    }
  }
  for (const angle of [HYBRID_CUT_START, HYBRID_CUT_END]) {
    builder.addTube(
      [
        [x0, Math.cos(angle) * radius, Math.sin(angle) * radius],
        [x1, Math.cos(angle) * radius, Math.sin(angle) * radius],
      ],
      0.022,
      "steel",
      12,
    );
  }

  // Outlet sump, fill/drain, vent and pressure-instrument bosses.
  builder.addFrustum(x1 + 0.22, 0.44, 0.24, 0.11, "hybridOxidizerSteel", {
    center: [0, -0.28, -0.32],
    capEnd: true,
    segments: 48,
  });
  for (const [x, y, z] of [
    [x0 - 0.16, -0.35, 0.48],
    [centerX - 0.18, 0.66, 0.45],
    [centerX + 0.32, 0.63, 0.58],
  ] as const) {
    builder.addFrustum(x, 0.18, 0.065, 0.065, "steel", {
      center: [0, y, z],
      capStart: true,
      capEnd: true,
      segments: 22,
    });
  }

  // Compact pressurant bottle and regulator package.
  builder.addEllipsoid(
    [-5.55, 0.62, 0.92],
    [0.52, 0.23, 0.23],
    "hybridHardware",
    22,
    48,
  );
  builder.addFrustum(-5.0, 0.22, 0.09, 0.075, "steel", {
    center: [0, 0.62, 0.92],
    capStart: true,
    capEnd: true,
    segments: 24,
  });
  builder.addTube(
    [
      [-4.9, 0.62, 0.92],
      [-4.58, 0.72, 0.62],
      [-4.2, 0.54, 0.38],
    ],
    0.035,
    "steel",
    14,
  );
}

function addHybridTankAndCaseMounts(builder: PropulsionGlbBuilder): void {
  for (const x of [-5.65, -4.42]) {
    builder.addFrustum(x, 0.15, 0.84, 0.84, "hybridStructure", {
      angleStart: Math.PI,
      angleEnd: 2 * Math.PI,
      segments: 72,
    });
    for (const y of [-0.58, 0.58]) {
      builder.addTube(
        [
          [x, y * 1.55, -1.8],
          [x, y * 1.12, -1.22],
          [x, y * 0.82, -0.72],
        ],
        0.052,
        "steel",
        12,
      );
    }
    builder.addBox([x, 0, -1.78], [0.34, 2.02, 0.12], "hybridStructure");
  }
  for (const x of [0.32, 2.48]) {
    builder.addFrustum(x, 0.16, 1.01, 1.01, "hybridStructure", {
      angleStart: Math.PI,
      angleEnd: 2 * Math.PI,
      segments: 84,
    });
    for (const y of [-0.72, 0.72]) {
      builder.addTube(
        [
          [x, y * 1.38, -1.8],
          [x, y, -1.28],
          [x, y * 0.66, -0.82],
        ],
        0.06,
        "hybridStructure",
        14,
      );
    }
    builder.addBox([x, 0, -1.78], [0.38, 2.16, 0.12], "hybridStructure");
  }
}

function addHybridControlValve(
  builder: PropulsionGlbBuilder,
  center: Vec3,
  actuatorRoll: number,
): void {
  builder.addEllipsoid(center, [0.23, 0.2, 0.2], "hybridHardware", 22, 48);
  builder.addFrustum(center[0] - 0.24, 0.08, 0.115, 0.115, "hybridInjector", {
    center: [0, center[1], center[2]],
    capStart: true,
    capEnd: true,
    segments: 28,
  });
  builder.addFrustum(center[0] + 0.24, 0.08, 0.115, 0.115, "hybridInjector", {
    center: [0, center[1], center[2]],
    capStart: true,
    capEnd: true,
    segments: 28,
  });
  builder.addBox(
    [center[0], center[1], center[2] + 0.28],
    [0.12, 0.38, 0.12],
    "hybridStructure",
    actuatorRoll,
  );
  builder.addTube(
    [
      [center[0], center[1], center[2] + 0.12],
      [center[0], center[1], center[2] + 0.31],
    ],
    0.032,
    "steel",
    12,
  );
}

function addHybridFeedAndControl(builder: PropulsionGlbBuilder): void {
  const line: Vec3[] = [
    [-3.72, -0.28, -0.32],
    [-3.46, -0.58, -0.64],
    [-2.78, -0.68, -0.7],
    [-2.04, -0.67, -0.56],
    [-1.44, -0.49, -0.28],
    [-0.72, -0.25, -0.08],
  ];
  builder.addTube(line, 0.076, "feedOxidizer", 24);
  builder.addTube(line, 0.045, "hybridInjector", 20);

  addHybridControlValve(builder, [-2.72, -0.68, -0.69], 0.18);
  addHybridControlValve(builder, [-1.58, -0.54, -0.34], -0.2);

  // Bellows, a compact venturi/regulator body and bolted unions make the feed
  // line mechanically readable while keeping cyan as subordinate coding.
  for (const x of [-2.42, -2.27, -2.12]) {
    builder.addFrustum(x, 0.045, 0.11, 0.11, "steel", {
      center: [0, -0.67, -0.61],
      segments: 30,
    });
  }
  builder.addFrustum(-1.08, 0.48, 0.17, 0.105, "hybridHardware", {
    center: [0, -0.36, -0.18],
    capStart: true,
    capEnd: true,
    segments: 48,
  });
  for (const x of [-3.42, -2.98, -2.48, -1.92, -1.38, -0.8]) {
    builder.addFrustum(x, 0.055, 0.105, 0.105, "hybridInjector", {
      center: [
        0,
        -0.59 + Math.min(1, (x + 3.42) / 2.6) * 0.29,
        -0.62 + Math.min(1, (x + 3.42) / 2.6) * 0.48,
      ],
      segments: 28,
    });
  }

  for (const [x, y, z] of [
    [-3.12, -0.64, -0.68],
    [-2.2, -0.67, -0.58],
    [-1.34, -0.46, -0.3],
  ] as const) {
    builder.addBox([x, y, z - 0.16], [0.11, 0.28, 0.05], "hybridStructure");
    builder.addTube(
      [
        [x, y, z - 0.12],
        [x, y * 1.12, -1.75],
      ],
      0.032,
      "hybridStructure",
      10,
    );
  }
}

function addHybridInjectorHead(builder: PropulsionGlbBuilder): void {
  builder.addEllipsoid(
    [-0.55, 0, 0],
    [0.34, 0.7, 0.7],
    "hybridInjector",
    26,
    64,
  );
  builder.addAnnularRing(-0.31, 0.16, 0.18, 0.84, "hybridInjector");
  builder.addFrustum(-0.22, 0.12, 0.7, 0.7, "hybridInjector", {
    capStart: true,
    capEnd: true,
    segments: 104,
  });
  for (let ring = 0; ring < 4; ring += 1) {
    const radius = 0.12 + ring * 0.13;
    const count = 8 + ring * 6;
    for (let hole = 0; hole < count; hole += 1) {
      const angle = (Math.PI * 2 * hole) / count + ring * 0.11;
      builder.addFrustum(-0.14, 0.13, 0.022, 0.015, "hybridThroat", {
        center: [0, Math.cos(angle) * radius, Math.sin(angle) * radius],
        capStart: true,
        capEnd: true,
        segments: 10,
      });
    }
  }
  for (let bolt = 0; bolt < 18; bolt += 1) {
    const angle = (Math.PI * 2 * bolt) / 18;
    builder.addFrustum(-0.42, 0.12, 0.027, 0.027, "lightMetal", {
      center: [0, Math.cos(angle) * 0.75, Math.sin(angle) * 0.75],
      capStart: true,
      capEnd: true,
      segments: 10,
    });
  }

  // A small side-mounted torch igniter intersects the injector head and
  // terminates in the port instead of floating beside the motor.
  builder.addFrustum(-0.18, 0.42, 0.075, 0.055, "igniterCeramic", {
    center: [0, 0.43, 0.53],
    capStart: true,
    capEnd: true,
    segments: 24,
  });
  builder.addTube(
    [
      [-0.18, 0.43, 0.53],
      [-0.03, 0.26, 0.3],
      [0.12, 0.12, 0.15],
    ],
    0.034,
    "igniterCeramic",
    12,
  );

  // Restrained distribution sheet begins after the drilled face and remains
  // confined to the fuel port.
  builder.addFrustum(0.11, 0.46, 0.035, 0.21, "hybridOxidizerFluid", {
    capStart: false,
    capEnd: false,
    segments: 56,
  });
}

function addHybridCaseAndGrain(builder: PropulsionGlbBuilder): void {
  const caseCenterX = 1.72;
  const caseLength = 4.18;
  builder.addFrustum(caseCenterX, caseLength, 1.02, 1.0, "hybridCase", {
    angleStart: HYBRID_CUT_START,
    angleEnd: HYBRID_CUT_END,
    segments: 156,
  });
  builder.addFrustum(caseCenterX, caseLength - 0.1, 0.93, 0.91, "rubber", {
    angleStart: HYBRID_CUT_START + 0.018,
    angleEnd: HYBRID_CUT_END - 0.018,
    segments: 152,
  });
  for (const x of [-0.22, 0.62, 1.52, 2.42, 3.28]) {
    builder.addFrustum(x, 0.075, 1.025, 1.01, "hybridStructure", {
      angleStart: HYBRID_CUT_START,
      angleEnd: HYBRID_CUT_END,
      segments: 116,
    });
  }
  for (const angle of [HYBRID_CUT_START, HYBRID_CUT_END]) {
    builder.addTube(
      [
        [-0.34, Math.cos(angle) * 1.02, Math.sin(angle) * 1.02],
        [1.72, Math.cos(angle) * 1.01, Math.sin(angle) * 1.01],
        [3.78, Math.cos(angle), Math.sin(angle)],
      ],
      0.028,
      "steel",
      12,
    );
  }

  // Two explicit section faces expose the five-lobed void and its narrow
  // pyrolysis stack at both ends of the grain, even before the user orbits.
  for (const x of [-0.075, 2.875]) {
    builder.addStarGrainSegment(
      x,
      0.055,
      0.88,
      0.305,
      0.505,
      5,
      "hybridFuelCutFace",
      {
        angleStart: 0,
        angleEnd: Math.PI * 2,
        angularSegments: 160,
        phaseRad: 0.18,
      },
    );
    builder.addStarGrainSegment(
      x + 0.032,
      0.032,
      0.545,
      0.285,
      0.485,
      5,
      "hybridChar",
      {
        angleStart: 0,
        angleEnd: Math.PI * 2,
        angularSegments: 160,
        phaseRad: 0.18,
      },
    );
  }

  const grainSegments = [
    { centerX: 0.37, length: 0.94, material: "hybridFuel" },
    { centerX: 1.39, length: 0.94, material: "hybridFuelCutFace" },
    { centerX: 2.41, length: 0.94, material: "hybridFuel" },
  ] as const;
  for (const segment of grainSegments) {
    builder.addStarGrainSegment(
      segment.centerX,
      segment.length,
      0.875,
      0.305,
      0.505,
      5,
      segment.material,
      {
        angleStart: HYBRID_CUT_START + 0.035,
        angleEnd: HYBRID_CUT_END - 0.035,
        angularSegments: 150,
        phaseRad: 0.18,
      },
    );
    builder.addStarGrainSegment(
      segment.centerX,
      segment.length + 0.012,
      0.535,
      0.285,
      0.485,
      5,
      "hybridChar",
      {
        angleStart: HYBRID_CUT_START + 0.045,
        angleEnd: HYBRID_CUT_END - 0.045,
        angularSegments: 150,
        phaseRad: 0.18,
      },
    );
  }

  // Inhibitor joints occupy the actual grain gaps and share the same port
  // geometry; they are not detached circumferential decorations.
  for (const x of [0.88, 1.9, 2.92]) {
    builder.addStarGrainSegment(x, 0.075, 0.89, 0.3, 0.5, 5, "rubber", {
      angleStart: HYBRID_CUT_START + 0.035,
      angleEnd: HYBRID_CUT_END - 0.035,
      angularSegments: 135,
      phaseRad: 0.18,
    });
  }

  // Narrow amber ribbons sit immediately inside selected star lobes. Leaving
  // most of the port as a dark void makes the wall-hugging boundary layer and
  // char band readable instead of turning the bore into a red solid volume.
  const visibleLobeAngles = [3.64, 4.84, 6.1, 7.35, 8.25];
  const flameAxialSegments: ReadonlyArray<readonly [number, number]> = [
    [-0.045, 0.835],
    [0.93, 1.855],
    [1.95, 2.86],
  ];
  for (const [x0, x1] of flameAxialSegments) {
    for (const angle of visibleLobeAngles) {
      const a0 = angle - 0.032;
      const a1 = angle + 0.032;
      const r0 = hybridPortRadius(a0) - 0.014;
      const r1 = hybridPortRadius(a1) - 0.014;
      builder.addShockSheet(
        [
          cylindricalPoint(x0, a0, r0),
          cylindricalPoint(x1, a0, r0),
          cylindricalPoint(x1, a1, r1),
          cylindricalPoint(x0, a1, r1),
        ],
        "hybridBoundaryFlame",
      );
    }
  }

  // Casting witnesses and longitudinal case service lines provide restrained
  // manufacturing detail without covering the cutaway.
  for (let station = 0; station < 18; station += 1) {
    const x = -0.05 + station * 0.19;
    builder.addBox(
      [x, -0.91, 0.52 + (station % 2) * 0.08],
      [0.09, 0.018, 0.028],
      station % 3 === 0 ? "hybridFuelCutFace" : "hybridFuel",
      station % 2 === 0 ? 0.18 : -0.18,
    );
  }
  builder.addTube(
    [
      [-0.1, -1.04, 0.62],
      [1.5, -1.02, 0.67],
      [3.48, -0.98, 0.58],
    ],
    0.024,
    "steel",
    12,
  );
}

function addHybridMixingChamberAndNozzle(builder: PropulsionGlbBuilder): void {
  // A real post-combustion volume separates the grain from the throat.
  builder.addFrustum(3.36, 0.82, 0.91, 0.35, "hybridCase", {
    angleStart: HYBRID_CUT_START,
    angleEnd: HYBRID_CUT_END,
    segments: 124,
  });
  builder.addFrustum(3.34, 0.73, 0.76, 0.24, "hybridAblative", {
    angleStart: HYBRID_CUT_START + 0.04,
    angleEnd: HYBRID_CUT_END - 0.04,
    segments: 116,
  });
  builder.addFrustum(3.25, 0.58, 0.5, 0.25, "combustionAmber", {
    capStart: false,
    capEnd: false,
    segments: 72,
  });
  builder.addAnnularRing(2.99, 0.14, 0.52, 0.98, "hybridInjector");
  builder.addAnnularRing(3.77, 0.18, 0.15, 0.39, "hybridThroat");
  for (let bolt = 0; bolt < 16; bolt += 1) {
    const angle = (Math.PI * 2 * bolt) / 16;
    builder.addFrustum(3.0, 0.13, 0.03, 0.03, "lightMetal", {
      center: [0, Math.cos(angle) * 0.89, Math.sin(angle) * 0.89],
      capStart: true,
      capEnd: true,
      segments: 10,
    });
  }

  const bellStartX = 3.72;
  const bellLength = 2.32;
  const outerRadius = (t: number): number =>
    0.34 + (0.91 - 0.34) * (0.16 * t + 0.84 * Math.pow(t, 0.56));
  const innerRadius = (t: number): number =>
    0.235 + (0.69 - 0.235) * (0.2 * t + 0.8 * Math.pow(t, 0.58));

  builder.addBellNozzle(
    bellStartX + bellLength / 2,
    bellLength,
    0.34,
    0.91,
    "hybridNozzleSteel",
    {
      angleStart: HYBRID_NOZZLE_CUT_START,
      angleEnd: HYBRID_NOZZLE_CUT_END,
      axialSegments: 44,
      radialSegments: 128,
    },
  );
  builder.addBellNozzle(
    bellStartX + bellLength / 2 - 0.025,
    bellLength - 0.12,
    0.27,
    0.77,
    "hybridAblative",
    {
      angleStart: HYBRID_NOZZLE_CUT_START + 0.035,
      angleEnd: HYBRID_NOZZLE_CUT_END - 0.035,
      axialSegments: 42,
      radialSegments: 120,
    },
  );
  builder.addBellNozzle(
    bellStartX + bellLength / 2 - 0.1,
    0.76,
    0.205,
    0.34,
    "hybridThroat",
    {
      angleStart: HYBRID_NOZZLE_CUT_START + 0.07,
      angleEnd: HYBRID_NOZZLE_CUT_END - 0.07,
      axialSegments: 24,
      radialSegments: 112,
    },
  );

  // Cut-edge coupons expose steel, phenolic and graphite as a real layer
  // stack. The bell remains one continuous curve with no accordion plates.
  for (const angle of [HYBRID_NOZZLE_CUT_START, HYBRID_NOZZLE_CUT_END]) {
    for (let station = 0; station < 12; station += 1) {
      const t0 = station / 12;
      const t1 = (station + 1) / 12;
      const point = (t: number, radius: number): Vec3 => [
        bellStartX + bellLength * t,
        Math.cos(angle) * radius,
        Math.sin(angle) * radius,
      ];
      const outer0 = outerRadius(t0);
      const outer1 = outerRadius(t1);
      const shellInner0 = outer0 - 0.07;
      const shellInner1 = outer1 - 0.07;
      const liner0 = innerRadius(t0);
      const liner1 = innerRadius(t1);
      builder.addShockSheet(
        [
          point(t0, outer0),
          point(t1, outer1),
          point(t1, shellInner1),
          point(t0, shellInner0),
        ],
        "hybridNozzleSteel",
      );
      builder.addShockSheet(
        [
          point(t0, shellInner0 - 0.008),
          point(t1, shellInner1 - 0.008),
          point(t1, liner1),
          point(t0, liner0),
        ],
        station < 4 ? "hybridThroat" : "hybridAblative",
      );
    }
  }
  builder.addFrustum(6.04, 0.09, 0.915, 0.915, "hybridNozzleSteel", {
    angleStart: HYBRID_NOZZLE_CUT_START,
    angleEnd: HYBRID_NOZZLE_CUT_END,
    segments: 124,
  });
  builder.addAnnularRing(6.045, 0.075, 0.72, 0.92, "hybridNozzleSteel");
  builder.addAnnularRing(6.01, 0.05, 0.62, 0.735, "hybridAblative");

  // The plume starts exactly at the 6.04 m exit plane and remains subordinate.
  builder.addBellNozzle(6.325, 0.57, 0.075, 0.23, "hybridPlume", {
    axialSegments: 16,
    radialSegments: 52,
  });
  builder.addBellNozzle(6.14, 0.2, 0.045, 0.105, "hybridBoundaryFlame", {
    axialSegments: 10,
    radialSegments: 40,
  });

  // A connected thrust frame carries the chamber and bell into the base rail.
  builder.addBox([3.02, 0, -1.48], [0.24, 1.9, 0.16], "hybridStructure");
  for (const y of [-0.78, 0.78]) {
    builder.addTube(
      [
        [3.02, y, -1.46],
        [3.02, y * 0.74, -0.92],
        [3.04, y * 0.62, -0.52],
      ],
      0.062,
      "steel",
      14,
    );
  }
  builder.addFrustum(4.88, 0.18, 0.72, 0.72, "hybridStructure", {
    angleStart: Math.PI,
    angleEnd: 2 * Math.PI,
    segments: 84,
  });
  for (const y of [-0.62, 0.62]) {
    builder.addTube(
      [
        [4.88, y * 1.4, -1.78],
        [4.88, y, -1.28],
        [4.88, y * 0.6, -0.64],
      ],
      0.052,
      "hybridStructure",
      12,
    );
  }
  builder.addBox([3.02, 0, -1.78], [0.42, 2.14, 0.12], "hybridStructure");
  builder.addBox([4.88, 0, -1.78], [0.42, 2.04, 0.12], "hybridStructure");
}

function buildHybrid(builder: PropulsionGlbBuilder): void {
  addHybridOxidizerVessel(builder);
  addHybridTankAndCaseMounts(builder);
  addHybridFeedAndControl(builder);
  addHybridInjectorHead(builder);
  addHybridCaseAndGrain(builder);
  addHybridMixingChamberAndNozzle(builder);
}

// Camera approaches from negative Y and positive Z. Keep the far 261-degree
// shell sector and remove the near upper quadrant so the first frame is a
// true cutaway rather than a closed opaque tube.
const TURBOFAN_CUT_START = 1.18 * Math.PI;
const TURBOFAN_CUT_END = 2.46 * Math.PI;

function addTurbofanBladeRing(
  builder: PropulsionGlbBuilder,
  options: {
    x: number;
    innerRadius: number;
    outerRadius: number;
    bladeCount: number;
    material: MaterialKey;
    twistRad: number;
    chordM: number;
    leadingEdges?: boolean;
    edgeMaterial?: MaterialKey;
  },
): void {
  const {
    x,
    innerRadius,
    outerRadius,
    bladeCount,
    material,
    twistRad,
    chordM,
    leadingEdges = false,
    edgeMaterial = "turbofanFanEdge",
  } = options;
  for (let blade = 0; blade < bladeCount; blade += 1) {
    const angle = (Math.PI * 2 * blade) / bladeCount;
    const rootSweep = angle - twistRad * 0.35;
    const midSweep = angle + twistRad * 0.42;
    const tipSweep = angle + twistRad;
    const midRadius = innerRadius + (outerRadius - innerRadius) * 0.54;
    const leadingRoot = cylindricalPoint(
      x - chordM * 0.42,
      rootSweep,
      innerRadius,
    );
    const leadingMid = cylindricalPoint(x - chordM * 0.27, midSweep, midRadius);
    const leadingTip = cylindricalPoint(
      x - chordM * 0.06,
      tipSweep,
      outerRadius,
    );
    const trailingRoot = cylindricalPoint(
      x + chordM * 0.5,
      rootSweep + 0.075,
      innerRadius * 1.03,
    );
    const trailingMid = cylindricalPoint(
      x + chordM * 0.42,
      midSweep + 0.11,
      midRadius,
    );
    const trailingTip = cylindricalPoint(
      x + chordM * 0.27,
      tipSweep + 0.085,
      outerRadius * 0.985,
    );
    const thickness = leadingEdges ? 0.026 : 0.014;
    const offsetX = (point: Vec3): Vec3 => [
      point[0] + thickness,
      point[1],
      point[2],
    ];

    builder.addShockSheet(
      [leadingRoot, trailingRoot, trailingMid, leadingMid],
      material,
    );
    builder.addShockSheet(
      [leadingMid, trailingMid, trailingTip, leadingTip],
      material,
    );
    builder.addShockSheet(
      [
        cylindricalPoint(x - chordM * 0.405, rootSweep + 0.012, innerRadius),
        cylindricalPoint(
          x + chordM * 0.485,
          rootSweep + 0.087,
          innerRadius * 1.03,
        ),
        cylindricalPoint(
          x + chordM * 0.41,
          midSweep + 0.122,
          midRadius * 1.012,
        ),
        cylindricalPoint(
          x - chordM * 0.255,
          midSweep + 0.012,
          midRadius * 1.012,
        ),
      ],
      leadingEdges ? edgeMaterial : material,
    );
    builder.addShockSheet(
      [
        offsetX(leadingMid),
        offsetX(trailingMid),
        offsetX(trailingRoot),
        offsetX(leadingRoot),
      ],
      material,
    );
    builder.addShockSheet(
      [
        offsetX(leadingTip),
        offsetX(trailingTip),
        offsetX(trailingMid),
        offsetX(leadingMid),
      ],
      material,
    );
    builder.addShockSheet(
      [leadingRoot, offsetX(leadingRoot), offsetX(leadingMid), leadingMid],
      leadingEdges ? edgeMaterial : material,
    );
    builder.addShockSheet(
      [leadingMid, offsetX(leadingMid), offsetX(leadingTip), leadingTip],
      leadingEdges ? "turbofanFanEdge" : material,
    );
    builder.addShockSheet(
      [trailingTip, offsetX(trailingTip), offsetX(trailingMid), trailingMid],
      material,
    );
    if (leadingEdges) {
      builder.addTube(
        [leadingRoot, leadingMid, leadingTip],
        0.012,
        edgeMaterial,
        8,
      );
    }
  }
}

function addTurbofanNacelleAndBypass(builder: PropulsionGlbBuilder): void {
  // Two physically separate skins make the annular bypass passage legible.
  builder.addFrustum(-1.0, 10.75, 1.7, 1.49, "turbofanNacelle", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 168,
  });
  builder.addFrustum(-0.98, 10.48, 1.59, 1.39, "turbofanStator", {
    angleStart: TURBOFAN_CUT_START + 0.018,
    angleEnd: TURBOFAN_CUT_END - 0.018,
    segments: 160,
  });
  builder.addFrustum(-0.18, 7.75, 0.78, 0.88, "turbofanNacelle", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 144,
  });
  builder.addFrustum(-0.2, 7.5, 0.72, 0.81, "turbofanStator", {
    angleStart: TURBOFAN_CUT_START + 0.018,
    angleEnd: TURBOFAN_CUT_END - 0.018,
    segments: 136,
  });

  // Rounded inlet lip and real cut edges establish nacelle wall thickness.
  for (const [x, inner, outer] of [
    [-6.34, 1.42, 1.72],
    [-6.22, 1.43, 1.73],
    [-6.07, 1.45, 1.7],
  ] as const) {
    builder.addAnnularRing(x, 0.1, inner, outer, "turbofanFanEdge");
  }
  for (const x of [-4.43, -2.35, -0.32, 1.68, 3.45]) {
    builder.addFrustum(x, 0.045, 1.51, 1.61, "turbofanNacelle", {
      angleStart: TURBOFAN_CUT_START,
      angleEnd: TURBOFAN_CUT_END,
      segments: 112,
    });
  }

  // Air traces remain subordinate to the tangible inner and outer duct walls.
  for (const angle of [0.42, 0.95, 1.55, 2.15]) {
    const bypassRadius = 1.15 + 0.05 * Math.sin(angle * 3);
    builder.addTube(
      [
        cylindricalPoint(-4.25, angle, bypassRadius),
        cylindricalPoint(-1.2, angle + 0.025, bypassRadius - 0.02),
        cylindricalPoint(2.0, angle + 0.04, bypassRadius - 0.055),
        cylindricalPoint(3.85, angle + 0.055, bypassRadius - 0.09),
      ],
      0.012,
      "turbofanBypassAir",
      8,
    );
  }

  // Structural bypass struts touch the core case and nacelle instead of
  // floating as decorative rings.
  for (const x of [-4.18, 1.9]) {
    for (let strut = 0; strut < 8; strut += 1) {
      const angle = (Math.PI * 2 * strut) / 8 + (x + 4.2) * 0.06;
      builder.addTube(
        [
          cylindricalPoint(x - 0.09, angle - 0.05, 0.79),
          cylindricalPoint(x + 0.08, angle + 0.04, 1.52),
        ],
        x < -4 ? 0.042 : 0.03,
        "turbofanStator",
        10,
      );
    }
  }
}

function addTurbofanFanAndOgv(builder: PropulsionGlbBuilder): void {
  builder.addFrustum(-5.48, 1.34, 0.08, 0.49, "turbofanFanEdge", {
    capStart: true,
    capEnd: true,
    segments: 96,
  });
  builder.addEllipsoid(
    [-5.87, 0, 0],
    [0.48, 0.32, 0.32],
    "turbofanFanComposite",
    28,
    72,
  );
  builder.addAnnularRing(-4.91, 0.18, 0.2, 0.52, "turbofanShaft");
  builder.addAnnularRing(-4.82, 0.08, 0.48, 0.61, "turbofanFanEdge");
  addTurbofanBladeRing(builder, {
    x: -4.92,
    innerRadius: 0.49,
    outerRadius: 1.47,
    bladeCount: 22,
    material: "turbofanFanComposite",
    twistRad: 0.43,
    chordM: 0.68,
    leadingEdges: true,
  });
  builder.addFrustum(-4.9, 0.1, 1.48, 1.48, "turbofanFanEdge", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 128,
  });

  addTurbofanBladeRing(builder, {
    x: -4.37,
    innerRadius: 0.66,
    outerRadius: 1.43,
    bladeCount: 30,
    material: "turbofanStator",
    twistRad: -0.18,
    chordM: 0.34,
  });
  builder.addAnnularRing(-4.26, 0.07, 0.57, 0.72, "turbofanNacelle");
  builder.addAnnularRing(-4.26, 0.07, 1.39, 1.5, "turbofanNacelle");

  // Core splitter makes the fan discharge diverge into bypass and core.
  builder.addBellNozzle(-4.04, 0.72, 0.55, 0.76, "turbofanNacelle", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    axialSegments: 18,
    radialSegments: 112,
  });
  builder.addAnnularRing(-4.32, 0.1, 0.48, 0.68, "turbofanFanEdge");
}

function addTurbofanCompressorCore(builder: PropulsionGlbBuilder): void {
  const boosterRows = [
    { x: -3.82, inner: 0.29, outer: 0.66, count: 22 },
    { x: -3.48, inner: 0.29, outer: 0.63, count: 23 },
    { x: -3.14, inner: 0.28, outer: 0.6, count: 24 },
  ];
  for (const [index, row] of boosterRows.entries()) {
    addTurbofanBladeRing(builder, {
      x: row.x,
      innerRadius: row.inner,
      outerRadius: row.outer,
      bladeCount: row.count,
      material: "turbofanCompressor",
      twistRad: 0.25 - index * 0.03,
      chordM: 0.22,
    });
    addTurbofanBladeRing(builder, {
      x: row.x + 0.17,
      innerRadius: row.inner * 1.03,
      outerRadius: row.outer * 0.98,
      bladeCount: row.count + 3,
      material: "turbofanStator",
      twistRad: -0.16,
      chordM: 0.13,
    });
    builder.addAnnularRing(
      row.x - 0.06,
      0.055,
      0.19,
      row.inner * 1.04,
      "turbofanShaft",
    );
  }

  for (let stage = 0; stage < 8; stage += 1) {
    const x = -2.72 + stage * 0.27 + (stage >= 4 ? 0.14 : 0);
    const outer = 0.57 - stage * 0.022;
    const inner = 0.285 - stage * 0.008;
    addTurbofanBladeRing(builder, {
      x,
      innerRadius: inner,
      outerRadius: outer,
      bladeCount: 26 + (stage % 3),
      material: "turbofanCompressor",
      twistRad: 0.2 - stage * 0.011,
      chordM: 0.17,
    });
    addTurbofanBladeRing(builder, {
      x: x + 0.135,
      innerRadius: inner * 1.02,
      outerRadius: outer * 0.985,
      bladeCount: 29 + (stage % 3),
      material: "turbofanStator",
      twistRad: -0.13,
      chordM: 0.105,
    });
    builder.addAnnularRing(
      x - 0.045,
      0.032,
      0.18,
      inner * 1.04,
      "turbofanShaft",
    );
    if (stage % 2 === 0) {
      builder.addFrustum(x + 0.02, 0.035, outer, outer + 0.075, "steel", {
        angleStart: TURBOFAN_CUT_START,
        angleEnd: TURBOFAN_CUT_END,
        segments: 84,
      });
    }
  }

  for (const [x, radius, material] of [
    [-4.08, 0.7, "turbofanFanEdge"],
    [-2.86, 0.64, "turbofanNacelle"],
    [-1.47, 0.59, "turbofanFanEdge"],
    [-0.38, 0.55, "turbofanNacelle"],
  ] as const) {
    builder.addFrustum(x, 0.085, radius, radius + 0.095, material, {
      angleStart: TURBOFAN_CUT_START,
      angleEnd: TURBOFAN_CUT_END,
      segments: 92,
    });
  }

  builder.addFrustum(-1.62, 5.0, 0.65, 0.49, "turbofanCoreAir", {
    capStart: false,
    capEnd: false,
    segments: 112,
  });
  builder.addFrustum(-1.6, 4.9, 0.73, 0.58, "turbofanNacelle", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 128,
  });

  // Bleed manifold, actuator ring and short links provide recognisable
  // variable-stator hardware outside the compressor case.
  builder.addTube(
    [
      [-2.75, -0.71, 0.28],
      [-1.82, -0.68, 0.32],
      [-0.72, -0.61, 0.28],
    ],
    0.028,
    "turbofanFanEdge",
    12,
  );
  for (let link = 0; link < 12; link += 1) {
    const x = -2.68 + link * 0.18;
    builder.addTube(
      [
        [x, -0.69, 0.29],
        [x + 0.07, -0.53, 0.18],
      ],
      0.012,
      "turbofanStator",
      8,
    );
  }
}

function addTurbofanCombustor(builder: PropulsionGlbBuilder): void {
  builder.addFrustum(0.38, 1.45, 0.5, 0.61, "turbofanCombustor", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 128,
  });
  builder.addFrustum(0.42, 1.28, 0.34, 0.4, "turbofanCeramic", {
    angleStart: TURBOFAN_CUT_START + 0.025,
    angleEnd: TURBOFAN_CUT_END - 0.025,
    segments: 120,
  });
  builder.addFrustum(0.46, 1.08, 0.27, 0.34, "turbofanHotGas", {
    capStart: false,
    capEnd: false,
    segments: 96,
  });
  builder.addAnnularRing(-0.34, 0.08, 0.36, 0.68, "turbofanFanEdge");
  builder.addAnnularRing(-0.2, 0.075, 0.45, 0.72, "turbofanCombustor");
  builder.addAnnularRing(1.1, 0.075, 0.4, 0.68, "turbofanCombustor");

  for (let nozzle = 0; nozzle < 16; nozzle += 1) {
    const angle = (Math.PI * 2 * nozzle) / 16;
    const outer = cylindricalPoint(-0.18, angle, 0.72);
    const inner = cylindricalPoint(0.02, angle + 0.035, 0.43);
    builder.addTube([outer, inner], 0.022, "copper", 10);
    builder.addFrustum(0.1, 0.18, 0.055, 0.038, "turbofanFanEdge", {
      center: [0, inner[1], inner[2]],
      capStart: true,
      capEnd: true,
      segments: 12,
    });
  }

  // Dark flush shadow plates read as recessed liner apertures. Their tangent
  // orientation avoids the former axial cylinders that looked like studs.
  for (let row = 0; row < 6; row += 1) {
    const x = 0.02 + row * 0.18;
    const radius = 0.49 + row * 0.004;
    const holes = 12 + (row % 2) * 2;
    for (let hole = 0; hole < holes; hole += 1) {
      const angle =
        (Math.PI * 2 * hole) / holes + (row % 2 === 0 ? 0 : Math.PI / holes);
      builder.addBox(
        [x, Math.cos(angle) * radius, Math.sin(angle) * radius],
        [row % 3 === 0 ? 0.075 : 0.055, 0.012, 0.042],
        "carbon",
        angle,
      );
    }
  }
  builder.addFrustum(-0.05, 0.065, 0.37, 0.53, "turbofanCeramic", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 96,
  });
  builder.addFrustum(1.03, 0.065, 0.39, 0.56, "turbofanCeramic", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 96,
  });
  builder.addTube(
    [
      [-0.3, -0.76, 0.5],
      [0.15, -0.73, 0.48],
      [0.78, -0.68, 0.43],
      [1.08, -0.61, 0.36],
    ],
    0.025,
    "copper",
    12,
  );
}

function addTurbofanTurbinesAndShafts(builder: PropulsionGlbBuilder): void {
  // LP shaft runs fan-to-rear-turbine; the smaller HP shaft links HPC and HPT.
  builder.addFrustum(-0.25, 9.55, 0.16, 0.16, "turbofanShaft", {
    capStart: true,
    capEnd: true,
    segments: 64,
  });
  builder.addFrustum(-0.25, 5.25, 0.082, 0.082, "turbofanFanEdge", {
    capStart: true,
    capEnd: true,
    segments: 48,
  });
  for (const x of [-4.38, -2.9, -0.38, 1.28, 3.32]) {
    builder.addAnnularRing(x, 0.12, 0.14, 0.29, "turbofanShaft");
    for (let strut = 0; strut < 6; strut += 1) {
      const angle = (Math.PI * 2 * strut) / 6 + x * 0.04;
      builder.addTube(
        [
          cylindricalPoint(x, angle, 0.18),
          cylindricalPoint(x + 0.05, angle + 0.04, 0.42),
        ],
        0.025,
        "turbofanShaft",
        10,
      );
    }
  }

  const turbineRows = [
    { x: 1.24, inner: 0.25, outer: 0.54, count: 25, hpt: true },
    { x: 1.58, inner: 0.25, outer: 0.52, count: 27, hpt: true },
    { x: 2.02, inner: 0.25, outer: 0.59, count: 24, hpt: false },
    { x: 2.45, inner: 0.24, outer: 0.62, count: 23, hpt: false },
    { x: 2.88, inner: 0.23, outer: 0.65, count: 22, hpt: false },
    { x: 3.31, inner: 0.22, outer: 0.68, count: 21, hpt: false },
  ];
  for (const [index, row] of turbineRows.entries()) {
    addTurbofanBladeRing(builder, {
      x: row.x,
      innerRadius: row.inner,
      outerRadius: row.outer,
      bladeCount: row.count,
      material: "turbofanTurbine",
      twistRad: -0.28 + index * 0.012,
      chordM: row.hpt ? 0.18 : 0.22,
    });
    addTurbofanBladeRing(builder, {
      x: row.x + 0.17,
      innerRadius: row.inner * 1.02,
      outerRadius: row.outer * 0.985,
      bladeCount: row.count + 2,
      material: "turbofanStator",
      twistRad: 0.18,
      chordM: 0.12,
    });
    builder.addAnnularRing(
      row.x - 0.05,
      0.04,
      0.15,
      row.inner * 1.04,
      "turbofanShaft",
    );
  }
  for (const [x, inner, outer, material] of [
    [1.1, 0.35, 0.63, "turbofanCombustor"],
    [1.82, 0.34, 0.7, "turbofanFanEdge"],
    [2.74, 0.38, 0.73, "turbofanCombustor"],
    [3.58, 0.4, 0.77, "turbofanFanEdge"],
  ] as const) {
    builder.addFrustum(x, 0.075, inner, outer, material, {
      angleStart: TURBOFAN_CUT_START,
      angleEnd: TURBOFAN_CUT_END,
      segments: 96,
    });
  }
  builder.addFrustum(2.2, 2.65, 0.46, 0.57, "turbofanHotGas", {
    capStart: false,
    capEnd: false,
    segments: 112,
  });
  builder.addFrustum(2.25, 2.9, 0.62, 0.73, "turbofanCombustor", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    segments: 128,
  });
}

function addTurbofanSeparateFlowExhaust(builder: PropulsionGlbBuilder): void {
  // Separate-flow architecture: the cold annulus and hot core keep distinct
  // metal boundaries through their exit planes.
  builder.addBellNozzle(4.28, 1.7, 1.4, 1.16, "turbofanNacelle", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    axialSegments: 36,
    radialSegments: 144,
  });
  builder.addBellNozzle(4.22, 1.55, 0.72, 0.58, "turbofanTurbine", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    axialSegments: 34,
    radialSegments: 128,
  });
  builder.addFrustum(4.18, 1.9, 0.34, 0.075, "turbofanShaft", {
    capStart: true,
    capEnd: true,
    segments: 96,
  });
  builder.addAnnularRing(5.1, 0.08, 1.08, 1.19, "turbofanFanEdge");
  builder.addAnnularRing(4.96, 0.07, 0.5, 0.62, "turbofanTurbine");
  builder.addBellNozzle(5.34, 0.5, 0.88, 0.99, "turbofanBypassAir", {
    angleStart: TURBOFAN_CUT_START,
    angleEnd: TURBOFAN_CUT_END,
    axialSegments: 14,
    radialSegments: 96,
  });

  for (let petal = 0; petal < 16; petal += 1) {
    const angle = (Math.PI * 2 * petal) / 16;
    builder.addShockSheet(
      [
        cylindricalPoint(3.55, angle - 0.055, 0.7),
        cylindricalPoint(4.42, angle - 0.035, 0.62),
        cylindricalPoint(4.55, angle + 0.025, 0.7),
        cylindricalPoint(3.55, angle + 0.055, 0.78),
      ],
      petal % 2 === 0 ? "turbofanTurbine" : "turbofanCombustor",
    );
  }

  for (const angle of [0.48, 1.18, 1.88]) {
    builder.addTube(
      [
        cylindricalPoint(3.72, angle, 1.08),
        cylindricalPoint(4.62, angle + 0.02, 0.98),
        cylindricalPoint(5.24, angle + 0.025, 0.92),
      ],
      0.015,
      "turbofanBypassAir",
      8,
    );
  }
  builder.addBellNozzle(5.2, 0.44, 0.26, 0.37, "turbofanHotGas", {
    axialSegments: 14,
    radialSegments: 64,
  });
}

function addTurbofanMaintenanceCradle(builder: PropulsionGlbBuilder): void {
  for (const x of [-2.85, 2.72]) {
    builder.addFrustum(x, 0.18, 1.49, 1.49, "turbofanMount", {
      angleStart: Math.PI,
      angleEnd: Math.PI * 2,
      segments: 92,
    });
    builder.addBox([x, 0, -1.69], [0.34, 2.18, 0.13], "turbofanMount");
    for (const y of [-0.88, 0.88]) {
      builder.addTube(
        [
          [x, y, -1.68],
          [x, y * 0.72, -1.38],
          [x, y * 0.38, -1.02],
        ],
        0.055,
        "turbofanMount",
        12,
      );
    }
  }
  builder.addTube(
    [
      [-2.85, -1.02, -1.72],
      [-0.2, -1.08, -1.73],
      [2.72, -1.02, -1.72],
    ],
    0.052,
    "turbofanMount",
    12,
  );
}

function buildTurbofan(builder: PropulsionGlbBuilder): void {
  addTurbofanNacelleAndBypass(builder);
  addTurbofanFanAndOgv(builder);
  addTurbofanCompressorCore(builder);
  addTurbofanCombustor(builder);
  addTurbofanTurbinesAndShafts(builder);
  addTurbofanSeparateFlowExhaust(builder);
  addTurbofanMaintenanceCradle(builder);
}

// Turbojet shell sectors deliberately omit the near upper quadrant seen by
// the default camera. The casing remains mechanically continuous around the
// far side, while the cut edges frame a readable maintenance cutaway.
const TURBOJET_CUT_START = 1.17 * Math.PI;
const TURBOJET_CUT_END = 2.45 * Math.PI;

function addTurbojetAirfoilRing(
  builder: PropulsionGlbBuilder,
  options: {
    x: number;
    innerRadius: number;
    outerRadius: number;
    bladeCount: number;
    rootChordM: number;
    tipChordM: number;
    sweepRad: number;
    camberRad: number;
    thicknessM: number;
    material: MaterialKey;
    role: "rotor" | "stator" | "ngv";
  },
): void {
  for (let blade = 0; blade < options.bladeCount; blade += 1) {
    const angle = (Math.PI * 2 * blade) / options.bladeCount;
    builder.addAirfoilBlade({
      x: options.x,
      angle,
      innerRadius: options.innerRadius,
      outerRadius: options.outerRadius,
      rootChordM: options.rootChordM,
      tipChordM: options.tipChordM,
      sweepRad: options.sweepRad,
      camberRad: options.camberRad,
      thicknessM: options.thicknessM,
      material: options.material,
      edgeMaterial: "turbojetCutEdge",
    });
    const attachmentRadius =
      options.role === "rotor"
        ? options.innerRadius - 0.018
        : options.outerRadius + 0.018;
    builder.addBox(
      cylindricalPoint(options.x - 0.015, angle, attachmentRadius),
      [
        options.rootChordM * 0.74,
        options.role === "rotor" ? 0.12 : 0.1,
        options.role === "rotor" ? 0.065 : 0.052,
      ],
      options.role === "rotor" ? "turbojetShaft" : "turbojetStator",
      angle,
    );
  }

  if (options.role === "rotor") {
    builder.addAnnularRing(
      options.x - 0.045,
      0.12,
      0.145,
      options.innerRadius * 1.04,
      "turbojetShaft",
    );
    builder.addAnnularRing(
      options.x + 0.055,
      0.045,
      options.innerRadius * 0.92,
      options.innerRadius * 1.1,
      "turbojetCutEdge",
    );
  } else {
    builder.addFrustum(
      options.x + 0.015,
      0.07,
      options.outerRadius,
      options.outerRadius + 0.055,
      options.role === "ngv" ? "turbojetCombustor" : "turbojetStator",
      {
        angleStart: TURBOJET_CUT_START,
        angleEnd: TURBOJET_CUT_END,
        segments: 104,
      },
    );
  }
}

function addTurbojetCasingSection(
  builder: PropulsionGlbBuilder,
  centerX: number,
  lengthM: number,
  startRadius: number,
  endRadius: number,
  material: MaterialKey = "turbojetCasing",
): void {
  builder.addFrustum(centerX, lengthM, startRadius, endRadius, material, {
    angleStart: TURBOJET_CUT_START,
    angleEnd: TURBOJET_CUT_END,
    segments: 132,
  });
}

function addTurbojetCasingFasteners(builder: PropulsionGlbBuilder): void {
  // Small flange fasteners make the sectional pressure shell read as a
  // manufactured assembly. They sit on the retained casing sector and never
  // bridge the deliberate inspection opening.
  const stations = [
    [-6.17, 1.12],
    [-5.08, 1.07],
    [-3.78, 0.98],
    [-2.48, 0.9],
    [-1.35, 0.83],
    [-0.48, 1.0],
    [0.82, 1.05],
    [2.72, 0.84],
    [4.78, 0.76],
    [5.88, 0.57],
  ] as const;
  for (const [station, radius] of stations) {
    for (let fastener = 0; fastener < 12; fastener += 1) {
      const angle =
        TURBOJET_CUT_START +
        ((TURBOJET_CUT_END - TURBOJET_CUT_START) * (fastener + 0.5)) / 12;
      builder.addBox(
        cylindricalPoint(station, angle, radius + 0.004),
        [0.046, 0.018, 0.025],
        "turbojetCutEdge",
        angle,
      );
    }
  }
}

function addTurbojetInletAndCompressor(builder: PropulsionGlbBuilder): void {
  // Rolled inlet lip and a short thick-walled bellmouth establish the engine
  // diameter. The spinner is physically tied to the shaft rather than
  // floating in the intake.
  addTurbojetCasingSection(builder, -5.68, 1.05, 1.08, 0.99);
  builder.addAnnularRing(-6.17, 0.16, 0.91, 1.105, "turbojetCutEdge");
  builder.addFrustum(-5.75, 0.92, 0.22, 0.36, "turbojetShaft", {
    capStart: true,
    capEnd: true,
    segments: 72,
  });
  builder.addEllipsoid(
    [-5.98, 0, 0],
    [0.54, 0.27, 0.27],
    "turbojetCompressor",
    28,
    64,
  );
  builder.addFrustum(-2.2, 7.1, 0.105, 0.135, "turbojetShaft", {
    capStart: true,
    capEnd: true,
    segments: 64,
  });

  addTurbojetAirfoilRing(builder, {
    x: -5.25,
    innerRadius: 0.28,
    outerRadius: 0.94,
    bladeCount: 18,
    material: "turbojetStator",
    rootChordM: 0.34,
    tipChordM: 0.25,
    sweepRad: 0.08,
    camberRad: 0.12,
    thicknessM: 0.048,
    role: "stator",
  });
  builder.addAnnularRing(-5.27, 0.11, 0.2, 0.31, "turbojetShaft");

  addTurbojetCasingSection(builder, -3.24, 3.88, 0.99, 0.76);
  const compressorStations = [-4.86, -4.34, -3.8, -3.15, -2.57, -1.99] as const;
  for (const [stage, x] of compressorStations.entries()) {
    const progress = stage / (compressorStations.length - 1);
    const outerRadius = 0.91 - progress * 0.22;
    const hubRadius = 0.3 + progress * 0.12;
    const bladeCount = 16 + stage;

    addTurbojetAirfoilRing(builder, {
      x,
      innerRadius: hubRadius,
      outerRadius,
      bladeCount,
      material: "turbojetCompressor",
      rootChordM: 0.24 - progress * 0.035,
      tipChordM: 0.18 - progress * 0.03,
      sweepRad: 0.2 - progress * 0.065,
      camberRad: 0.095 - progress * 0.025,
      thicknessM: 0.042 - progress * 0.008,
      role: "rotor",
    });
    addTurbojetAirfoilRing(builder, {
      x: x + 0.25,
      innerRadius: hubRadius * 1.018,
      outerRadius: outerRadius * 0.98,
      bladeCount: bladeCount - 1,
      material: "turbojetStator",
      rootChordM: 0.18,
      tipChordM: 0.24,
      sweepRad: -0.07,
      camberRad: -0.12 + progress * 0.02,
      thicknessM: 0.034,
      role: "stator",
    });
  }

  // Three restrained annulus ribbons communicate compression without
  // tinting every blade cyan.
  for (const angle of [3.95, 4.65, 5.35]) {
    builder.addTube(
      [
        cylindricalPoint(-5.08, angle, 0.82),
        cylindricalPoint(-3.4, angle + 0.025, 0.69),
        cylindricalPoint(-1.6, angle + 0.045, 0.56),
      ],
      0.018,
      "turbojetColdFlow",
      8,
    );
  }

  // Integrated module flanges, bleed manifold and variable-stator links.
  for (const [x, radius] of [
    [-5.08, 0.995],
    [-4.06, 0.92],
    [-2.86, 0.83],
    [-1.35, 0.765],
  ] as const) {
    builder.addFrustum(x, 0.075, radius, radius + 0.07, "turbojetCutEdge", {
      angleStart: TURBOJET_CUT_START,
      angleEnd: TURBOJET_CUT_END,
      segments: 108,
    });
  }
  builder.addTube(
    [
      [-4.42, -0.88, 0.4],
      [-3.38, -0.82, 0.43],
      [-2.3, -0.76, 0.39],
      [-1.42, -0.7, 0.32],
    ],
    0.026,
    "turbojetCutEdge",
    12,
  );
  for (let link = 0; link < 9; link += 1) {
    const x = -4.22 + link * 0.31;
    const radius = 0.84 - link * 0.021;
    builder.addTube(
      [
        [x, -radius - 0.055, 0.36],
        [x + 0.065, -radius * 0.76, 0.23],
      ],
      0.011,
      "turbojetStator",
      8,
    );
  }
}

function addTurbojetDiffuserAndCombustor(builder: PropulsionGlbBuilder): void {
  // Compressor discharge diffuser and annular case remain a continuous
  // pressure boundary; the inner liner is sectioned on the same cut plane.
  addTurbojetCasingSection(builder, -0.88, 0.78, 0.76, 0.93);
  addTurbojetCasingSection(
    builder,
    0.12,
    1.42,
    0.93,
    0.97,
    "turbojetCombustor",
  );
  builder.addFrustum(-0.82, 0.68, 0.49, 0.61, "turbojetStator", {
    angleStart: TURBOJET_CUT_START + 0.04,
    angleEnd: TURBOJET_CUT_END - 0.04,
    segments: 112,
  });
  builder.addBellNozzle(-0.48, 0.56, 0.47, 0.57, "turbojetLiner", {
    angleStart: TURBOJET_CUT_START + 0.055,
    angleEnd: TURBOJET_CUT_END - 0.055,
    axialSegments: 32,
    radialSegments: 124,
  });
  builder.addFrustum(0.16, 0.82, 0.57, 0.585, "turbojetLiner", {
    angleStart: TURBOJET_CUT_START + 0.055,
    angleEnd: TURBOJET_CUT_END - 0.055,
    segments: 124,
  });
  builder.addFrustum(0.18, 0.7, 0.4, 0.43, "turbojetFlame", {
    angleStart: 1.33 * Math.PI,
    angleEnd: 2.18 * Math.PI,
    segments: 88,
  });

  // True recessed primary and dilution apertures are represented by short
  // radial bores, not flat rectangular decals on the liner skin.
  for (let row = 0; row < 3; row += 1) {
    const x = -0.06 + row * 0.24;
    const holes = row === 1 ? 16 : 20;
    const radius = 0.582 + row * 0.003;
    for (let hole = 0; hole < holes; hole += 1) {
      const angle =
        (Math.PI * 2 * hole) / holes + (row % 2 === 0 ? 0 : Math.PI / holes);
      builder.addTube(
        [
          cylindricalPoint(x, angle, radius - 0.018),
          cylindricalPoint(x, angle, radius + 0.018),
        ],
        row === 1 ? 0.022 : 0.014,
        "turbojetShaft",
        12,
      );
    }
  }

  // A single external ring manifold follows the dome. Every short nozzle
  // drop terminates at a recessed conical swirl cup on the dome face.
  const manifoldPoints: Vec3[] = [];
  for (let point = 0; point <= 36; point += 1) {
    const angle = 2.22 + (1.56 * point) / 36;
    manifoldPoints.push(cylindricalPoint(-0.68, angle, 0.86));
  }
  builder.addTube(manifoldPoints, 0.024, "turbojetTurbine", 14);
  for (let swirler = 0; swirler < 9; swirler += 1) {
    const angle = 2.32 + swirler * 0.17;
    const cupCenter = cylindricalPoint(0, angle, 0.515);
    builder.addTube(
      [
        cylindricalPoint(-0.68, angle, 0.86),
        cylindricalPoint(-0.65, angle + 0.012, 0.68),
        cylindricalPoint(-0.59, angle + 0.02, 0.54),
      ],
      0.012,
      "turbojetTurbine",
      10,
    );
    builder.addFrustum(-0.48, 0.18, 0.065, 0.042, "turbojetLiner", {
      center: [0, cupCenter[1], cupCenter[2]],
      segments: 24,
    });
    builder.addFrustum(-0.565, 0.035, 0.026, 0.026, "turbojetShaft", {
      center: [0, cupCenter[1], cupCenter[2]],
      capEnd: true,
      segments: 16,
    });
    builder.addEllipsoid(
      [-0.575, cupCenter[1], cupCenter[2]],
      [0.024, 0.067, 0.067],
      "turbojetCutEdge",
      12,
      24,
    );
    builder.addEllipsoid(
      [-0.59, cupCenter[1], cupCenter[2]],
      [0.026, 0.038, 0.038],
      "turbojetShaft",
      10,
      20,
    );
    builder.addTube(
      [
        cylindricalPoint(-0.57, angle, 0.54),
        cylindricalPoint(-0.5, angle, 0.515),
      ],
      0.01,
      "turbojetLiner",
      10,
    );
  }

  // A deep converging transition duct closes the annular liner into the
  // first NGV; its aft ring makes the handoff visually explicit.
  builder.addBellNozzle(0.76, 0.56, 0.585, 0.66, "turbojetHotWall", {
    angleStart: TURBOJET_CUT_START + 0.055,
    angleEnd: TURBOJET_CUT_END - 0.055,
    axialSegments: 28,
    radialSegments: 124,
  });
  builder.addFrustum(1.03, 0.13, 0.64, 0.69, "turbojetTurbine", {
    angleStart: TURBOJET_CUT_START + 0.06,
    angleEnd: TURBOJET_CUT_END - 0.06,
    segments: 112,
  });
  for (const [x, radius] of [
    [-0.48, 0.93],
    [0.82, 0.98],
  ] as const) {
    builder.addFrustum(x, 0.08, radius, radius + 0.075, "turbojetCutEdge", {
      angleStart: TURBOJET_CUT_START,
      angleEnd: TURBOJET_CUT_END,
      segments: 112,
    });
  }
}

function addTurbojetTurbinesAndFrames(builder: PropulsionGlbBuilder): void {
  addTurbojetCasingSection(builder, 1.68, 1.65, 0.94, 0.77);

  const rows = [
    {
      x: 1.14,
      outer: 0.7,
      inner: 0.34,
      role: "ngv",
      count: 14,
      material: "turbojetCombustor",
    },
    {
      x: 1.52,
      outer: 0.71,
      inner: 0.32,
      role: "rotor",
      count: 13,
      material: "turbojetTurbine",
    },
    {
      x: 1.98,
      outer: 0.74,
      inner: 0.31,
      role: "ngv",
      count: 14,
      material: "turbojetCombustor",
    },
    {
      x: 2.38,
      outer: 0.77,
      inner: 0.29,
      role: "rotor",
      count: 12,
      material: "turbojetTurbineHot",
    },
  ] as const;
  for (const row of rows) {
    addTurbojetAirfoilRing(builder, {
      x: row.x,
      innerRadius: row.inner,
      outerRadius: row.outer,
      bladeCount: row.count,
      material: row.material,
      rootChordM: row.role === "rotor" ? 0.27 : 0.3,
      tipChordM: row.role === "rotor" ? 0.2 : 0.24,
      sweepRad: row.role === "rotor" ? -0.2 : 0.07,
      camberRad: row.role === "rotor" ? -0.13 : 0.15,
      thicknessM: row.role === "rotor" ? 0.048 : 0.04,
      role: row.role,
    });
  }
  for (const [x, inner, outer] of [
    [1.02, 0.66, 0.75],
    [1.76, 0.68, 0.77],
    [2.18, 0.71, 0.8],
    [2.68, 0.72, 0.81],
  ] as const) {
    builder.addFrustum(x, 0.055, inner, outer, "turbojetCutEdge", {
      angleStart: TURBOJET_CUT_START,
      angleEnd: TURBOJET_CUT_END,
      segments: 104,
    });
  }

  // Front and rear bearing housings are carried by real radial frames.
  for (const [x, housingRadius, frameRadius] of [
    [-5.18, 0.25, 0.92],
    [-0.55, 0.24, 0.68],
    [2.78, 0.27, 0.72],
  ] as const) {
    builder.addAnnularRing(
      x,
      0.16,
      housingRadius * 0.62,
      housingRadius,
      "turbojetShaft",
    );
    for (let strut = 0; strut < 7; strut += 1) {
      const angle = (Math.PI * 2 * strut) / 7 + 0.1;
      builder.addTube(
        [
          cylindricalPoint(x, angle, housingRadius),
          cylindricalPoint(x + 0.055, angle + 0.045, frameRadius),
        ],
        0.026,
        "turbojetShaft",
        10,
      );
    }
  }
  builder.addFrustum(0.7, 4.25, 0.17, 0.2, "turbojetShaft", {
    capStart: true,
    capEnd: true,
    segments: 56,
  });
  builder.addFrustum(0.58, 3.45, 0.085, 0.095, "turbojetCutEdge", {
    capStart: true,
    capEnd: true,
    segments: 48,
  });
}

function addTurbojetTailpipeAndMounts(builder: PropulsionGlbBuilder): void {
  // Rear frame, exhaust cone and tailpipe form one causal assembly. The
  // convergent nozzle continues the same shell instead of stacking cones.
  addTurbojetCasingSection(builder, 3.78, 2.28, 0.77, 0.68, "turbojetTailpipe");
  builder.addFrustum(3.68, 2.15, 0.29, 0.075, "turbojetShaft", {
    capStart: true,
    capEnd: true,
    segments: 88,
  });
  builder.addFrustum(3.68, 2.02, 0.39, 0.12, "turbojetHotWall", {
    angleStart: TURBOJET_CUT_START + 0.04,
    angleEnd: TURBOJET_CUT_END - 0.04,
    segments: 112,
  });
  builder.addFrustum(3.82, 2.02, 0.63, 0.57, "turbojetHotWall", {
    angleStart: TURBOJET_CUT_START + 0.05,
    angleEnd: TURBOJET_CUT_END - 0.05,
    segments: 124,
  });
  builder.addBellNozzle(5.34, 1.12, 0.68, 0.49, "turbojetTailpipe", {
    angleStart: TURBOJET_CUT_START,
    angleEnd: TURBOJET_CUT_END,
    axialSegments: 34,
    radialSegments: 132,
  });
  builder.addBellNozzle(5.3, 0.98, 0.57, 0.43, "turbojetHotWall", {
    angleStart: TURBOJET_CUT_START + 0.055,
    angleEnd: TURBOJET_CUT_END - 0.055,
    axialSegments: 30,
    radialSegments: 120,
  });
  for (const x of [3.22, 4.34]) {
    for (let standoff = 0; standoff < 5; standoff += 1) {
      const angle =
        TURBOJET_CUT_START +
        ((TURBOJET_CUT_END - TURBOJET_CUT_START) * (standoff + 0.5)) / 5;
      builder.addTube(
        [cylindricalPoint(x, angle, 0.59), cylindricalPoint(x, angle, 0.7)],
        0.013,
        "turbojetCutEdge",
        8,
      );
    }
  }
  for (const [x, radius] of [
    [2.72, 0.77],
    [4.78, 0.69],
    [5.88, 0.5],
  ] as const) {
    builder.addFrustum(x, 0.08, radius, radius + 0.065, "turbojetCutEdge", {
      angleStart: TURBOJET_CUT_START,
      angleEnd: TURBOJET_CUT_END,
      segments: 108,
    });
  }

  // Compact nozzle actuators and rear-frame struts separate the structural
  // shell, hot-wall liner and centerbody in rear-oblique inspection.
  for (let actuator = 0; actuator < 7; actuator += 1) {
    const angle =
      TURBOJET_CUT_START +
      ((TURBOJET_CUT_END - TURBOJET_CUT_START) * (actuator + 0.5)) / 7;
    builder.addTube(
      [
        cylindricalPoint(4.7, angle, 0.78),
        cylindricalPoint(5.15, angle + 0.018, 0.69),
        cylindricalPoint(5.72, angle + 0.035, 0.56),
      ],
      0.018,
      "turbojetCutEdge",
      10,
    );
  }
  for (let strut = 0; strut < 8; strut += 1) {
    const angle = (Math.PI * 2 * strut) / 8 + 0.08;
    builder.addTube(
      [
        cylindricalPoint(3.0, angle, 0.29),
        cylindricalPoint(3.08, angle + 0.055, 0.7),
      ],
      0.025,
      "turbojetShaft",
      10,
    );
  }
  builder.addAnnularRing(5.9, 0.1, 0.42, 0.52, "turbojetCutEdge");

  // Exhaust begins at the nozzle exit plane and stays visually subordinate.
  builder.addBellNozzle(6.15, 0.52, 0.075, 0.21, "turbojetExhaust", {
    axialSegments: 14,
    radialSegments: 52,
  });

  // Compact saddles and diagonal thrust links connect the engine to the base.
  for (const x of [-3.95, 2.92]) {
    builder.addFrustum(x, 0.16, 0.81, 0.81, "turbojetMount", {
      angleStart: Math.PI,
      angleEnd: Math.PI * 2,
      segments: 82,
    });
    builder.addBox([x, 0, -1.44], [0.32, 1.55, 0.13], "turbojetMount");
    for (const y of [-0.65, 0.65]) {
      builder.addTube(
        [
          [x, y, -1.42],
          [x, y * 0.72, -1.04],
          [x, y * 0.48, -0.72],
        ],
        0.046,
        "turbojetMount",
        12,
      );
    }
  }
  builder.addTube(
    [
      [-3.95, -0.78, -1.46],
      [-0.35, -0.82, -1.47],
      [2.92, -0.78, -1.46],
    ],
    0.045,
    "turbojetMount",
    12,
  );
}

function buildTurbojet(builder: PropulsionGlbBuilder): void {
  addTurbojetInletAndCompressor(builder);
  addTurbojetDiffuserAndCombustor(builder);
  addTurbojetTurbinesAndFrames(builder);
  addTurbojetTailpipeAndMounts(builder);
  addTurbojetCasingFasteners(builder);
}

function buildRamjet(builder: PropulsionGlbBuilder): void {
  // Fixed-geometry inlet and continuous far-side cutaway casing.
  builder.addFrustum(-3.88, 3.8, 1.32, 1.18, "ramjetCasing", {
    segments: 112,
    angleStart: -0.53 * Math.PI,
    angleEnd: 0.53 * Math.PI,
  });
  builder.addAnnularRing(-5.8, 0.13, 1.04, 1.34, "ramjetCutEdge");
  builder.addFrustum(-6.02, 0.84, 0.045, 0.42, "ramjetCenterbody", {
    capEnd: true,
    segments: 88,
  });
  builder.addFrustum(-5.18, 0.84, 0.42, 0.62, "ramjetCenterbody", {
    capStart: true,
    capEnd: true,
    segments: 88,
  });
  builder.addFrustum(-4.22, 1.08, 0.62, 0.49, "ramjetCenterbody", {
    capStart: true,
    capEnd: true,
    segments: 88,
  });
  builder.addFrustum(-3.25, 0.86, 0.49, 0.28, "ramjetCenterbody", {
    capStart: true,
    capEnd: true,
    segments: 88,
  });
  for (const angle of [-0.9, 0, 0.9]) {
    builder.addTube(
      [
        cylindricalPoint(-3.25, angle, 0.3),
        cylindricalPoint(-2.95, angle, 1.06),
      ],
      0.045,
      "ramjetCenterbody",
      14,
    );
  }
  addRamjetShockTrain(builder);

  // Annular diffuser/isolator flow expands as the centerbody contracts.
  builder.addFrustum(-4.05, 3.15, 0.78, 1.0, "ramjetCompressedFlow", {
    segments: 96,
    angleStart: -0.48 * Math.PI,
    angleEnd: 0.48 * Math.PI,
  });
  for (const x of [-4.7, -3.55, -2.25]) {
    builder.addPartialAnnularRing(
      x,
      0.045,
      1.04,
      1.2,
      "ramjetCutEdge",
      -0.53 * Math.PI,
      0.53 * Math.PI,
      56,
    );
  }
  // The final inlet-support plane marks the minimum annular area before the
  // diffuser opens into the combustor; it remains a partial structural arc.
  builder.addPartialAnnularRing(
    -2.92,
    0.055,
    0.31,
    1.07,
    "ramjetCenterbody",
    -0.48 * Math.PI,
    0.48 * Math.PI,
    62,
  );
  builder.addTube(
    [
      [-5.55, 1.17, 0.38],
      [-3.25, 1.08, 0.34],
      [-1.3, 1.03, 0.3],
      [-0.72, 0.95, 0.52],
    ],
    0.035,
    "ramjetFuelHardware",
    14,
  );

  // Open combustor: outer pressure shell, internal perforated liner, connected
  // fuel delivery and attached vee-gutter flameholders.
  builder.addFrustum(0.25, 4.45, 1.16, 1.12, "ramjetCasing", {
    segments: 112,
    angleStart: -0.53 * Math.PI,
    angleEnd: 0.53 * Math.PI,
  });
  builder.addFrustum(0.55, 3.55, 0.79, 0.84, "ramjetLiner", {
    segments: 104,
    angleStart: -0.49 * Math.PI,
    angleEnd: 0.49 * Math.PI,
  });
  addRamjetInjectorManifold(builder);
  addRamjetLinerPorts(builder);
  addRamjetFlameholders(builder);
  // A staged, narrow flame leaves clear air around injector tips and vee
  // gutters: bright recirculation kernel, orange reaction zone, then a faint
  // contained hot-gas envelope that reaches the thermal transition.
  builder.addFrustum(0.58, 0.66, 0.075, 0.17, "ramjetFlameCore", {
    segments: 64,
  });
  builder.addFrustum(1.14, 1.1, 0.14, 0.29, "ramjetFlameMid", {
    segments: 72,
  });
  builder.addFrustum(1.88, 1.82, 0.25, 0.43, "ramjetHotGas", {
    segments: 80,
  });
  for (const x of [0.64, 1.36, 2.08]) {
    builder.addPartialAnnularRing(
      x,
      0.042,
      0.86,
      1.12,
      "ramjetCutEdge",
      -0.53 * Math.PI,
      0.53 * Math.PI,
      56,
    );
  }

  // Thermal transition, throat and two-layer nozzle are one connected path.
  builder.addFrustum(3.0, 1.18, 0.84, 0.47, "ramjetHeatStain", {
    segments: 104,
    angleStart: -0.53 * Math.PI,
    angleEnd: 0.53 * Math.PI,
  });
  builder.addFrustum(3.0, 1.02, 0.72, 0.39, "ramjetHotGas", {
    segments: 80,
  });
  builder.addBellNozzle(4.42, 2.3, 0.47, 0.96, "ramjetNozzle", {
    angleStart: -0.53 * Math.PI,
    angleEnd: 0.53 * Math.PI,
    axialSegments: 28,
    radialSegments: 104,
  });
  builder.addBellNozzle(4.42, 2.18, 0.39, 0.84, "ramjetHeatStain", {
    angleStart: -0.49 * Math.PI,
    angleEnd: 0.49 * Math.PI,
    axialSegments: 26,
    radialSegments: 96,
  });
  // Discrete hot-wall bands provide a restrained circumferential temperature
  // progression without a fake texture or detached decorative hardware.
  for (const band of [
    { x: 3.5, inner: 0.39, outer: 0.53, material: "ramjetNozzleHot" as const },
    { x: 4.18, inner: 0.53, outer: 0.69, material: "ramjetHeatStain" as const },
    { x: 4.9, inner: 0.68, outer: 0.86, material: "ramjetNozzle" as const },
  ]) {
    builder.addPartialAnnularRing(
      band.x,
      0.11,
      band.inner,
      band.outer,
      band.material,
      -0.49 * Math.PI,
      0.49 * Math.PI,
      64,
    );
  }
  for (const x of [3.58, 4.42, 5.54]) {
    const innerRadius = x < 4 ? 0.44 : x < 5 ? 0.58 : 0.82;
    builder.addPartialAnnularRing(
      x,
      0.055,
      innerRadius,
      0.98,
      "ramjetCutEdge",
      -0.53 * Math.PI,
      0.53 * Math.PI,
      62,
    );
  }
  builder.addPartialAnnularRing(
    5.58,
    0.085,
    0.82,
    1.0,
    "ramjetExitEdge",
    -0.54 * Math.PI,
    0.54 * Math.PI,
    76,
  );

  // Three nested layers all begin at the actual exit plane (x=5.58).
  builder.addFrustum(6.05, 0.94, 0.78, 0.46, "ramjetExhaust", {
    segments: 88,
  });
  builder.addFrustum(6.0, 0.84, 0.5, 0.23, "ramjetPlumeBody", {
    segments: 80,
  });
  builder.addFrustum(5.93, 0.7, 0.24, 0.09, "ramjetPlumeCore", {
    segments: 72,
  });
  addRamjetCutawayEdges(builder);
  addRamjetInspectionCradle(builder);
}

function buildScramjet(builder: PropulsionGlbBuilder): void {
  addScramjetRampInlet(builder);
  addScramjetShockDiagnostics(builder);
  addScramjetIsolator(builder);
  addScramjetFuelAndFlameholding(builder);
  addScramjetCombustor(builder);
  addScramjetIntegratedNozzle(builder);
  addScramjetInspectionCradle(builder);
}

export function createPropulsionInspectionGlb(
  kind: Exclude<StageKind, "coast">,
): ArrayBuffer {
  const builder = new PropulsionGlbBuilder();
  addStudioBase(builder, kind);
  if (kind === "solid") buildSolid(builder);
  else if (kind === "liquid") buildLiquid(builder);
  else if (kind === "hybrid") buildHybrid(builder);
  else if (kind === "turbofan") buildTurbofan(builder);
  else if (kind === "turbojet") buildTurbojet(builder);
  else if (kind === "ramjet") buildRamjet(builder);
  else buildScramjet(builder);
  return builder.buildGlb();
}

export function createPropulsionInspectionGlbUrl(
  kind: Exclude<StageKind, "coast">,
): string {
  return URL.createObjectURL(
    new Blob([createPropulsionInspectionGlb(kind)], {
      type: "model/gltf-binary",
    }),
  );
}
