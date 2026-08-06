/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/mission/area_aim.cpp — implementation.
//
// CATEGORY: design_only

#include "jihad/mission/area_aim.hpp"

#include "jihad/math/geodesy.hpp"  // F-ENV-2: wgs84::EARTH_MEAN_RADIUS_M

#include <cmath>

namespace jihad::mission {

AreaAimResult resolve_area_aim(const AreaTarget& target) {
    AreaAimResult r;
    if (target.shape == AreaShape::Circle) {
        if (target.geometry.size() < 3) {
            r.reason = "circle area requires [lat, lon, radius]";
            return r;
        }
        r.lat_rad = target.geometry[0];
        r.lon_rad = target.geometry[1];
        r.alt_m   = 0.0;
        r.valid   = true;
        return r;
    }
    if (target.shape == AreaShape::Rectangle) {
        if (target.geometry.size() < 4) {
            r.reason = "rectangle area requires [lat, lon, half_w, half_h]";
            return r;
        }
        r.lat_rad = target.geometry[0];
        r.lon_rad = target.geometry[1];
        r.alt_m   = 0.0;
        r.valid   = true;
        return r;
    }
    if (target.shape == AreaShape::Polygon) {
        if (target.geometry.size() < 6 ||
            (target.geometry.size() % 2) != 0) {
            r.reason = "polygon needs ≥ 3 (lat, lon) pairs";
            return r;
        }
        // Centroid via simple arithmetic mean of vertices. For small
        // polygons (< 100 km extent) the difference from the geometric
        // centroid is < 1 % — sufficient for aim-point.
        Scalar lat_sum = 0.0;
        Scalar lon_sum = 0.0;
        const std::size_t n = target.geometry.size() / 2;
        for (std::size_t i = 0; i < n; ++i) {
            lat_sum += target.geometry[2 * i];
            lon_sum += target.geometry[2 * i + 1];
        }
        r.lat_rad = lat_sum / static_cast<Scalar>(n);
        r.lon_rad = lon_sum / static_cast<Scalar>(n);
        r.alt_m   = 0.0;
        r.valid   = true;
        return r;
    }
    r.reason = "unrecognized area shape";
    return r;
}

Scalar area_acceptance_radius_m(const AreaTarget& target) {
    switch (target.shape) {
        case AreaShape::Circle:
            return target.geometry.size() >= 3 ? target.geometry[2] : 0.0;
        case AreaShape::Rectangle: {
            // Half-diagonal of a rectangle = sqrt(w² + h²).
            if (target.geometry.size() < 4) return 0.0;
            const Scalar w = target.geometry[2];
            const Scalar h = target.geometry[3];
            return std::sqrt(w * w + h * h);
        }
        case AreaShape::Polygon: {
            // Max distance from centroid to vertex (approximate spherical).
            if (target.geometry.size() < 6) return 0.0;
            const auto centroid = resolve_area_aim(target);
            if (!centroid.valid) return 0.0;
            // F-ENV-2 (J-R-ENV-4): use canonical mean Earth radius instead
            // of a local magic literal. Identical value, single source.
            constexpr Scalar Re = jihad::math::wgs84::EARTH_MEAN_RADIUS_M;
            Scalar max_d = 0.0;
            for (std::size_t i = 0; i + 1 < target.geometry.size(); i += 2) {
                const Scalar dlat = target.geometry[i] - centroid.lat_rad;
                const Scalar dlon = target.geometry[i + 1] - centroid.lon_rad;
                const Scalar dx = Re * dlat;
                const Scalar dy = Re * dlon * std::cos(centroid.lat_rad);
                const Scalar d = std::sqrt(dx * dx + dy * dy);
                if (d > max_d) max_d = d;
            }
            return max_d;
        }
    }
    return 0.0;
}

}  // namespace jihad::mission
