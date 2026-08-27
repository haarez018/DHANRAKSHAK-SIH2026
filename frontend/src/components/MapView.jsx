import React, { useEffect, useRef } from "react";
import L from "leaflet";
import { riskColor, riskRadiusMeters } from "../risk.js";

// India-wide default view (national dataset spans Mumbai→Delhi→Kolkata→Chennai).
const CENTER = [22.9, 79.0];
const ZOOM = 5;

export default function MapView({ mode = "activity", clusters = [], cashout = null, selectedId, onSelect }) {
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

  // redraw whenever data or mode changes
  useEffect(() => {
    const map = mapRef.current;
    const layer = layerRef.current;
    if (!map || !layer) return;
    layer.clearLayers();
    markersRef.current = {};

    const pts = [];

    if (mode === "cashout") {
      const zones = cashout?.cashout_zones || [];
      const atms = cashout?.candidate_atms || [];
      // Cash-out zones: amber circles (distinct from red activity hotspots).
      zones.forEach((z) => {
        const circle = L.circle([z.centroid_lat, z.centroid_lng], {
          radius: 1500 + z.watch_score * 3500,
          color: "#f0a726",
          weight: 1.5,
          fillColor: "#f0a726",
          fillOpacity: 0.28,
          dashArray: "4 4",
        });
        const like = z.forecast ? `${z.forecast.likelihood_pct}% · ${z.forecast.predicted_window}` : "";
        circle.bindTooltip(
          `Cash-out zone #${z.zone_id} · ${z.area_name}<br/>${like} (inferred likelihood)`,
          { direction: "top" }
        );
        circle.addTo(layer);
        pts.push([z.centroid_lat, z.centroid_lng]);
      });
      // Candidate ATMs: distinct square markers.
      atms.forEach((a) => {
        const icon = L.divIcon({
          className: "atm-marker",
          html: `<div class="atm-dot" title="${a.bank}">▣</div>`,
          iconSize: [16, 16],
          iconAnchor: [8, 8],
        });
        const m = L.marker([a.lat, a.lng], { icon });
        m.bindTooltip(
          `${a.bank} · ${a.name}<br/>candidate — monitor · ${a.distance_km}km from zone #${a.nearest_zone_id}`,
          { direction: "top" }
        );
        m.addTo(layer);
        pts.push([a.lat, a.lng]);
      });
    } else {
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
        pts.push([c.centroid_lat, c.centroid_lng]);
      });
    }

    if (pts.length > 0) {
      map.fitBounds(L.latLngBounds(pts).pad(0.25), { animate: false });
    }
  }, [mode, clusters, cashout, selectedId, onSelect]);

  // emphasize the selected cluster (activity mode only)
  useEffect(() => {
    if (mode === "cashout") return;
    Object.entries(markersRef.current).forEach(([id, circle]) => {
      circle.setStyle && circle.setStyle({ weight: Number(id) === selectedId ? 3 : 1.5 });
    });
    if (selectedId != null && markersRef.current[selectedId]) {
      const c = markersRef.current[selectedId];
      mapRef.current?.panTo(c.getLatLng(), { animate: true });
    }
  }, [selectedId, mode]);

  const cashoutMode = mode === "cashout";
  return (
    <div className="map-wrap" style={{ position: "absolute", inset: 0 }}>
      <div id="map" className="map" />
      <div className="map-hint">
        {cashoutMode ? (
          <>
            <strong>Predicted cash-out</strong> — inferred mule withdrawal hubs +
            candidate ATMs. Not confirmed withdrawals.
          </>
        ) : (
          <>Fraud activity — where complaints cluster · deeper red = higher recent activity</>
        )}
      </div>
      <div className="map-legend" aria-hidden="true">
        {cashoutMode ? (
          <>
            <div>Cash-out watch</div>
            <div style={{ display: "flex", gap: 8, marginTop: 4, alignItems: "center" }}>
              <span style={{ color: "#f0a726" }}>◯ zone</span>
              <span style={{ color: "#f0a726" }}>▣ candidate ATM</span>
            </div>
          </>
        ) : (
          <>
            <div>Activity score</div>
            <div className="ramp" />
            <div className="ramp-labels">
              <span>low</span>
              <span>high</span>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
