"use client";

import {
  GeolocateControl,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
  type MapGeoJSONFeature,
  type MapMouseEvent,
} from "maplibre-gl";
import type { Point } from "geojson";
import { useCallback, useEffect, useRef, useState } from "react";

import type { JobFilterState, MapPinsResponse } from "@hiringmap/shared-types";
import { type Bbox, fetchMapPins } from "@/lib/api";
import { mapStyleUrl } from "@/lib/mapStyle";

import { INTERACTIVE_LAYERS, installPinLayers, setPinData } from "./pinLayers";

import "maplibre-gl/dist/maplibre-gl.css";

/** Panning fires constantly; only the pause at the end is worth a request. */
const BBOX_DEBOUNCE_MS = 300;
//: How deep a cluster click is allowed to drill.
//
// Must stay comfortably above the zoom at which the API switches from clusters
// to individual companies. The old ceiling of 15 sat right at that boundary,
// so a dense cluster could reach it and then refuse to open at all.
const MAX_DRILL_ZOOM = 17;

// Served from public/ by scripts/copy-maplibre-worker.mjs. Next's bundler does
// not emit MapLibre's module worker, and without it the style never parses and
// the map stays blank with no error.
setWorkerUrl("/maplibre/maplibre-gl-worker.mjs");

export type Camera = { lat: number; lng: number; zoom: number };

type Props = {
  camera: Camera;
  filters: Partial<JobFilterState>;
  onCameraChange: (camera: Camera) => void;
  onSelectCompany: (slug: string, locationId: number) => void;
  onResult: (response: MapPinsResponse | null, loading: boolean) => void;
  flyTo: { lat: number; lng: number; zoom: number; nonce: number } | null;
};

export function MapView({
  camera,
  filters,
  onCameraChange,
  onSelectCompany,
  onResult,
  flyTo,
}: Props) {
  const container = useRef<HTMLDivElement>(null);
  const map = useRef<MapLibreMap | null>(null);
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  const inFlight = useRef<AbortController | null>(null);
  const [ready, setReady] = useState(false);

  // Filters and callbacks change often and must not re-run the
  // map-construction effect, so the long-lived listeners read them from refs.
  // Written in an effect rather than during render: React may discard a render
  // pass, and a ref mutated there can end up holding a value that never
  // committed.
  const filtersRef = useRef(filters);
  const callbacks = useRef({ onCameraChange, onSelectCompany, onResult });
  useEffect(() => {
    filtersRef.current = filters;
  }, [filters]);
  useEffect(() => {
    callbacks.current = { onCameraChange, onSelectCompany, onResult };
  }, [onCameraChange, onSelectCompany, onResult]);

  const load = useCallback(async (instance: MapLibreMap) => {
    // Abort the request already in the air: while someone is panning, every
    // response but the last is wasted work and can arrive out of order.
    inFlight.current?.abort();
    const controller = new AbortController();
    inFlight.current = controller;

    const bounds = instance.getBounds();
    const bbox: Bbox = {
      minLng: bounds.getWest(),
      minLat: bounds.getSouth(),
      maxLng: bounds.getEast(),
      maxLat: bounds.getNorth(),
    };

    callbacks.current.onResult(null, true);
    try {
      const response = await fetchMapPins(
        bbox,
        instance.getZoom(),
        filtersRef.current,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setPinData(instance, response);
      callbacks.current.onResult(response, false);
    } catch (error) {
      if (controller.signal.aborted || (error as Error).name === "AbortError") return;
      callbacks.current.onResult(null, false);
    }
  }, []);

  const scheduleLoad = useCallback(
    (instance: MapLibreMap) => {
      if (debounce.current) clearTimeout(debounce.current);
      debounce.current = setTimeout(() => void load(instance), BBOX_DEBOUNCE_MS);
    },
    [load],
  );

  useEffect(() => {
    if (!container.current || map.current) return;

    const instance = new MapLibreMap({
      container: container.current,
      style: mapStyleUrl(),
      center: [camera.lng, camera.lat],
      zoom: camera.zoom,
      attributionControl: { compact: true },
      // India only. Letting someone pan to Peru shows an empty map and looks
      // broken rather than intentional.
      maxBounds: [
        [60, 2],
        [105, 40],
      ],
      minZoom: 3.2,
    });
    map.current = instance;
    if (process.env.NODE_ENV !== "production") {
      // Debug handle. A blank map has very few outward symptoms, and being
      // able to interrogate the instance from the console is worth one line.
      (window as unknown as { __map?: MapLibreMap }).__map = instance;
    }

    instance.addControl(new NavigationControl({ showCompass: false }), "bottom-right");
    instance.addControl(
      new GeolocateControl({ trackUserLocation: false }),
      "bottom-right",
    );

    // MapLibre reports style, tile and layer failures through this event and
    // nowhere else. Without it a bad layer spec silently produces a blank map.
    instance.on("error", (event) => {
      console.error("[map]", event.error?.message ?? event);
    });

    // Our pins must not depend on the basemap finishing.
    //
    // MapLibre only fires `load` once every style asset has resolved, sprite
    // sheet and glyphs included. When a tile vendor blocks or stalls one of
    // those, `isStyleLoaded()` stays false forever -- and gating the data layer
    // on `load` meant the whole product went blank because someone else's
    // sprite failed. `styledata` fires as soon as the style's layers exist,
    // which is all we need to add our own source on top.
    let started = false;
    const start = () => {
      if (started) return;
      started = true;
      try {
        installPinLayers(instance);
      } catch (error) {
        console.error("[map] failed to install pin layers", error);
        return;
      }
      setReady(true);
      void load(instance);
    };

    instance.on("load", start);
    instance.on("styledata", () => {
      if ((instance.getStyle()?.layers?.length ?? 0) > 0) start();
    });

    instance.on("moveend", () => {
      const center = instance.getCenter();
      callbacks.current.onCameraChange({
        lat: Number(center.lat.toFixed(5)),
        lng: Number(center.lng.toFixed(5)),
        zoom: Number(instance.getZoom().toFixed(2)),
      });
      scheduleLoad(instance);
    });

    const selectFrom = (feature: MapGeoJSONFeature) => {
      const slug = feature.properties?.slug as string | undefined;
      const locationId = Number(feature.properties?.locationId ?? 0);
      if (slug) callbacks.current.onSelectCompany(slug, locationId);
    };

    const onPinClick = (event: MapMouseEvent) => {
      const features = instance.queryRenderedFeatures(event.point, {
        layers: INTERACTIVE_LAYERS.filter((layer) => instance.getLayer(layer)),
      }) as MapGeoJSONFeature[];
      const feature = features[0];
      if (!feature) return;

      const kind = feature.properties?.kind as string | undefined;
      if (kind === "company") {
        selectFrom(feature);
        return;
      }
      // A rollup or cluster is a "zoom me in" affordance, not a destination.
      //
      // The ceiling has to stay above the zoom the API starts returning
      // individual companies at, or the affordance lies: clicking a cluster
      // that is already at the ceiling recentres by zero and nothing happens,
      // which is exactly how a 900-job Bengaluru pin became unopenable.
      const [lng, lat] = (feature.geometry as Point).coordinates;
      const step = kind === "state" ? 3 : 2.5;
      instance.easeTo({
        center: [lng!, lat!],
        zoom: Math.min(instance.getZoom() + step, MAX_DRILL_ZOOM),
        duration: 600,
      });
    };

    instance.on("click", onPinClick);
    for (const layer of INTERACTIVE_LAYERS) {
      instance.on("mouseenter", layer, () => {
        instance.getCanvas().style.cursor = "pointer";
      });
      instance.on("mouseleave", layer, () => {
        instance.getCanvas().style.cursor = "";
      });
    }

    // MapLibre only listens for `window` resize, so the canvas keeps whatever
    // size the container had at mount. Anything that resizes the container
    // without resizing the window -- a drawer opening, a layout settling after
    // hydration -- leaves the map drawn into a stale box with dead space beside
    // it, and hit testing lands in the wrong place because the canvas and the
    // element disagree about where things are.
    const resizeObserver = new ResizeObserver(() => instance.resize());
    resizeObserver.observe(container.current);

    return () => {
      resizeObserver.disconnect();
      if (debounce.current) clearTimeout(debounce.current);
      inFlight.current?.abort();
      instance.remove();
      map.current = null;
    };
    // Mount once. Camera and filters are handled by the effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Refetch when filters change, without moving the camera.
  useEffect(() => {
    if (!ready || !map.current) return;
    void load(map.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready, load, JSON.stringify(filters)]);

  // Search results and "near me" fly the camera.
  useEffect(() => {
    if (!flyTo || !map.current) return;
    map.current.flyTo({
      center: [flyTo.lng, flyTo.lat],
      zoom: flyTo.zoom,
      duration: 1200,
      essential: true,
    });
  }, [flyTo]);

  return <div ref={container} className="h-full w-full" data-testid="map" />;
}

export default MapView;
