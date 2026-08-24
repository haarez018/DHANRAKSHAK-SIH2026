import React, { useEffect, useRef } from "react";
import L from "leaflet";
import { riskColor, riskRadiusMeters } from "../risk.js";

// Maharashtra-ish center + zoom to hold Mumbai/Pune/Nagpur/Nashik/Aurangabad.
const CENTER = [19.6, 75.3];
const ZOOM = 7;

export default function MapView({ clusters, selectedId, onSelect }) {
  const mapRef = useRef(null);
  const layerRef = useRef(null);
  const markersRef = useRef({});

  // init once
  useEffect(() => {
    const map = L.map("map", {
      center: CENTER,
      zoom: ZOOM,
      zoomControl: true,
      attributionControl: true,
    });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "© OpenStreetMap contributors",
    }).addTo(map);
    layerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    // Leaflet caches the container size at init. If the container wasn't at its
    // final size yet (layout still settling) the map renders grey / half-drawn.
    // Force a recalc after paint, and again whenever the container resizes.
    const invalidate = () => map.invalidateSize({ animate: false });
    const t1 = setTimeout(invalidate, 0);
    const t2 = setTimeout(invalidate, 250);
    const ro = new ResizeObserver(invalidate);
    const container = document.getElementById("map");
    if (container) ro.observe(container);
    window.addEventListener("resize", invalidate);

    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      ro.disconnect();
      window.removeEventListener("resize", invalidate);
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // redraw clusters whenever they change
  useEffect(() => {
    const map = mapRef.current;
    const layer = layerRef.current;
    if (!map || !layer) return;
    layer.clearLayers();
    markersRef.current = {};

    clusters.forEach((c) => {
      const color = riskColor(c.activity_score);
      const circle = L.circle([c.centroid_lat, c.centroid_lng], {
        radius: riskRadiusMeters(c.activity_score),
        color,
        weight: c.cluster_id === selectedId ? 3 : 1.5,
        fillColor: color,
        fillOpacity: 0.42,
      });
      circle.on("click", () => onSelect(c.cluster_id));
      circle.bindTooltip(
        `#${c.cluster_id} ${c.area_name} · ${c.activity_score.toFixed(2)}`,
        { direction: "top", offset: [0, -4] }
      );
      circle.addTo(layer);
      markersRef.current[c.cluster_id] = circle;
    });

    if (clusters.length > 0) {
      const bounds = L.latLngBounds(
        clusters.map((c) => [c.centroid_lat, c.centroid_lng])
      );
      map.fitBounds(bounds.pad(0.25), { animate: false });
    }
  }, [clusters, selectedId, onSelect]);

  // emphasize the selected cluster
  useEffect(() => {
    Object.entries(markersRef.current).forEach(([id, circle]) => {
      circle.setStyle({ weight: Number(id) === selectedId ? 3 : 1.5 });
    });
    if (selectedId != null && markersRef.current[selectedId]) {
      const c = markersRef.current[selectedId];
      mapRef.current?.panTo(c.getLatLng(), { animate: true });
    }
  }, [selectedId]);

  return (
    <div className="map-wrap" style={{ position: "absolute", inset: 0 }}>
      <div id="map" className="map" />
      {clusters.length > 0 && (
        <div className="map-hint">
          {clusters.length} geographic clusters · deeper red = higher recent activity
        </div>
      )}
      <div className="map-legend" aria-hidden="true">
        <div>Activity score</div>
        <div className="ramp" />
        <div className="ramp-labels">
          <span>low</span>
          <span>high</span>
        </div>
      </div>
    </div>
  );
}
