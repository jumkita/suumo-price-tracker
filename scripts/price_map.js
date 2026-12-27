(function () {
  var LAST_SEEN_KEY = "suumo-last-seen-v1";
  // The stored day becomes part of the dated index URL, so only plain dates are used.
  var ISO_DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;
  var WATCHLIST_KEY = "suumo-watchlist-v1";
  var PREFS_KEY = "suumo-buyer-prefs-v2";
  var LOW_FILL = [232, 243, 239];
  var HIGH_FILL = [15, 92, 76];
  var NO_DATA_FILL = "#e6e0d6";
  var MAP_WIDTH = 640;
  var MAP_HEIGHT = 520;
  var LEGEND_HEIGHT = 40;
  var METRIC_LABELS = { mean: "平均", median: "中央値" };
  var KIND_LABELS = { ward: "23区", city: "市部" };
  var mapRoot = document.getElementById("price-map");
  var mapMount = document.getElementById("price-map-svg");
  var mapDetail = document.getElementById("price-map-detail");
  var mapCaption = document.getElementById("price-map-caption");
  var mapKind = "ward";
  var mapMetric = "mean";
  var listings = [];
  var snapshotDate = mapRoot ? mapRoot.getAttribute("data-snapshot-date") || "" : "";
  var lowSampleCount = numberAttr("data-low-sample", 20);
  var suspectPct = numberAttr("data-suspect-pct", 30);
  var geojson = null;
  var selectedWard = "";
  var selectedTown = "";
  var townGeo = {};
  var townLabelPoints = {};
  var townTable = document.getElementById("town-price-table");
  var townSource = document.getElementById("town-map-source");
  var mapTooltip = document.getElementById("price-map-tooltip");
  var areaCodes = readAreaCodes();

  function readAreaCodes() {
    var node = document.getElementById("area-codes");
    if (!node) return {};
    try {
      var parsed = JSON.parse(node.textContent || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (err) {
      return {};
    }
  }

  function numberAttr(name, fallback) {
    var value = mapRoot ? Number(mapRoot.getAttribute(name)) : NaN;
    return Number.isFinite(value) && value > 0 ? value : fallback;
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // Watchlist entries come from localStorage, so only SUUMO links are rendered as anchors.
  function safeListingUrl(url) {
    var text = String(url || "");
    return /^https:\/\/suumo\.jp\//.test(text) ? text : "";
  }

  function suumoKey(url) {
    var match = String(url || "").match(/nc_(\d+)/);
    return match ? "nc_" + match[1] : "";
  }

  function readJson(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      if (!raw) return fallback;
      var parsed = JSON.parse(raw);
      return parsed == null ? fallback : parsed;
    } catch (err) {
      return fallback;
    }
  }

  function writeJson(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch (err) {
      /* ignore quota / private mode */
    }
  }

  function currentPrefs() {
    var saved = readJson(PREFS_KEY, {});
    return {
      wards: saved.wards || [],
      priceMin: saved.priceMin != null ? saved.priceMin : saved.price_min_man,
      priceMax: saved.priceMax != null ? saved.priceMax : saved.price_max_man,
      minBuiltYear: saved.minBuiltYear != null ? saved.minBuiltYear : saved.min_built_year,
      maxAge: saved.maxAge != null ? saved.maxAge : saved.max_built_age,
      minArea: saved.minArea != null ? saved.minArea : saved.min_area_sqm,
      maxWalk: saved.maxWalk != null ? saved.maxWalk : saved.max_walk_minutes,
      layouts: saved.layouts || [],
    };
  }

  function prefsAreEmpty(prefs) {
    return (
      (!prefs.wards || !prefs.wards.length) &&
      prefs.priceMin == null &&
      prefs.priceMax == null &&
      prefs.minBuiltYear == null &&
      prefs.maxAge == null &&
      prefs.minArea == null &&
      prefs.maxWalk == null &&
      (!prefs.layouts || !prefs.layouts.length)
    );
  }

  function layoutToken(text) {
    var match = String(text || "")
      .toUpperCase()
      .replace(/\s+/g, "")
      .match(/(\d+)(S?L?D?K)/);
    if (!match) return null;
    return { rooms: Number(match[1]), kind: match[2].replace("S", "") };
  }

  function layoutMatches(listing, wanted) {
    if (!wanted || !wanted.length) return true;
    var got = layoutToken(listing);
    if (!got) return false;
    for (var i = 0; i < wanted.length; i += 1) {
      var raw = wanted[i];
      var plus = raw.slice(-1) === "+";
      var need = layoutToken(plus ? raw.slice(0, -1) : raw);
      if (!need) continue;
      if (plus) {
        if (got.rooms >= need.rooms && got.kind.indexOf(need.kind) !== -1) return true;
      } else if (got.rooms === need.rooms && got.kind === need.kind) {
        return true;
      }
    }
    return false;
  }

  function builtAge(builtYear) {
    var match = String(builtYear || "").match(/(1[89]\d{2}|20\d{2})/);
    if (!match || snapshotDate.length < 4) return null;
    return Math.max(0, Number(snapshotDate.slice(0, 4)) - Number(match[1]));
  }

  function listingMatchesPrefs(item, prefs) {
    if (prefsAreEmpty(prefs)) return true;
    if (prefs.wards.length && prefs.wards.indexOf(item.ward) === -1) return false;
    if (prefs.priceMin != null && (item.price_man == null || item.price_man < prefs.priceMin)) {
      return false;
    }
    if (prefs.priceMax != null && (item.price_man == null || item.price_man > prefs.priceMax)) {
      return false;
    }
    if (prefs.minBuiltYear != null) {
      var yearMatch = String(item.built_year || "").match(/(1[89]\d{2}|20\d{2})/);
      var year = yearMatch ? Number(yearMatch[1]) : null;
      if (year == null || year < prefs.minBuiltYear) return false;
    }
    if (prefs.maxAge != null) {
      var age = builtAge(item.built_year);
      if (age == null || age > prefs.maxAge) return false;
    }
    if (prefs.minArea != null && (item.area_sqm == null || item.area_sqm < prefs.minArea)) {
      return false;
    }
    if (prefs.maxWalk != null && (item.walk_minutes == null || item.walk_minutes > prefs.maxWalk)) {
      return false;
    }
    if (prefs.layouts.length && !layoutMatches(item.layout, prefs.layouts)) return false;
    return true;
  }

  function median(values) {
    if (!values.length) return null;
    var sorted = values.slice().sort(function (a, b) {
      return a - b;
    });
    var mid = Math.floor(sorted.length / 2);
    if (sorted.length % 2) return sorted[mid];
    return (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function summarize(units) {
    var sum = units.reduce(function (acc, value) {
      return acc + value;
    }, 0);
    return {
      priced_count: units.length,
      mean_man: units.length ? sum / units.length : null,
      median_man: median(units),
    };
  }

  function townStem(name) {
    var text = String(name || "");
    var stem = text.replace(/(?:[一二三四五六七八九十]+|\d+)丁目$/, "");
    return stem || text;
  }

  function foldTownName(name) {
    return String(name || "")
      .replace(/ヶ/g, "ケ")
      .replace(/鶯/g, "鴬")
      .replace(/濤/g, "涛")
      .replace(/塚/g, "塚")
      .replace(/﨑/g, "崎")
      .replace(/髙/g, "高")
      .replace(/德/g, "徳")
      .replace(/簞/g, "箪")
      .replace(/戶/g, "戸")
      .replace(/神/g, "神");
  }

  function geoTownStems(geoNames) {
    var stems = {};
    (geoNames || []).forEach(function (name) {
      var stem = townStem(name);
      if (stem) stems[foldTownName(stem)] = stem;
    });
    return stems;
  }

  function alignTownToGeo(name, geoStems) {
    var stem = townStem(name);
    if (!stem) return "";
    var folded = geoStems || {};
    var exact = folded[foldTownName(stem)];
    if (exact) return exact;
    if (stem.indexOf("大字") === 0 && stem.length > 2) {
      if (folded[foldTownName(stem.slice(2))]) return folded[foldTownName(stem.slice(2))];
    } else if (folded[foldTownName("大字" + stem)]) {
      return folded[foldTownName("大字" + stem)];
    }
    if (stem.slice(-1) === "町" && stem.length > 1) {
      return folded[foldTownName(stem.slice(0, -1))] || stem;
    }
    return folded[foldTownName(stem + "町")] || stem;
  }

  function extraTownStats(townStats, geoNames) {
    var geoStems = geoTownStems(geoNames);
    var extra = {};
    Object.keys(townStats || {}).forEach(function (town) {
      var aligned = alignTownToGeo(town, geoStems);
      if (!aligned || geoStems[foldTownName(aligned)]) return;
      extra[aligned] = townStats[town];
    });
    return extra;
  }

  function labelPointFor(code, town) {
    var towns = townLabelPoints[code] || {};
    if (towns[town]) return towns[town];
    var folded = foldTownName(town);
    var keys = Object.keys(towns);
    for (var i = 0; i < keys.length; i += 1) {
      if (foldTownName(keys[i]) === folded) return towns[keys[i]];
    }
    return null;
  }

  function aggregateTowns(prefs, ward, geoNames) {
    var grouped = {};
    var geoStems = geoTownStems(geoNames);
    listings.forEach(function (item) {
      if (item.ward !== ward || !item.town) return;
      if (!listingMatchesPrefs(item, prefs)) return;
      var key = alignTownToGeo(item.town, geoStems);
      if (!key) return;
      if (!grouped[key]) grouped[key] = [];
      if (item.tsubo_man != null) grouped[key].push(item.tsubo_man);
    });
    var stats = {};
    Object.keys(grouped).forEach(function (town) {
      stats[town] = summarize(grouped[town]);
    });
    return stats;
  }

  function resolveTownDisplay(townStats, geoNames) {
    var display = {};
    var geoStems = geoTownStems(geoNames);
    geoNames.forEach(function (name) {
      if (!name) return;
      var stem = alignTownToGeo(name, geoStems);
      var stat = townStats[stem] || townStats[townStem(name)] || {};
      display[name] = {
        priced_count: stat.priced_count || 0,
        mean_man: stat.mean_man == null ? null : stat.mean_man,
        median_man: stat.median_man == null ? null : stat.median_man,
        label: stem,
        filterTown: stem,
      };
    });
    return display;
  }

  function townTableRows(townStats) {
    return Object.keys(townStats).map(function (town) {
      return { town: town, stat: townStats[town] };
    });
  }

  function aggregate(prefs) {
    var grouped = {};
    listings.forEach(function (item) {
      if (!listingMatchesPrefs(item, prefs)) return;
      if (!grouped[item.ward]) grouped[item.ward] = [];
      if (item.tsubo_man != null) grouped[item.ward].push(item.tsubo_man);
    });
    var stats = {};
    Object.keys(grouped).forEach(function (ward) {
      stats[ward] = summarize(grouped[ward]);
    });
    return stats;
  }

  function classify(name) {
    if (!name) return "other";
    if (name.slice(-1) === "区") return "ward";
    if (name.slice(-1) === "市") return "city";
    return "other";
  }

  function colorFor(value, vmin, vmax) {
    if (value == null) return NO_DATA_FILL;
    var ratio = vmax === vmin ? 1 : (value - vmin) / (vmax - vmin);
    var channels = LOW_FILL.map(function (low, index) {
      return Math.round(low + (HIGH_FILL[index] - low) * ratio);
    });
    return "rgb(" + channels.join(",") + ")";
  }

  function metricLabel() {
    return METRIC_LABELS[mapMetric] || METRIC_LABELS.mean;
  }

  function valueText(value, pricedCount) {
    if (value == null) return "-";
    return String(Math.round(value)) + (pricedCount < lowSampleCount ? "*" : "");
  }

  function townLabelMarkup(cx, cy, stem, value, count, showName) {
    var valueMarkup = escapeHtml(valueText(value, count));
    if (!showName) {
      return (
        '<text class="price-map-label price-map-value" x="' +
        cx.toFixed(1) +
        '" y="' +
        cy.toFixed(1) +
        '" text-anchor="middle" font-size="10" font-weight="700" fill="#1c1a17"' +
        ' stroke="#fffdf8" stroke-width="2.5" stroke-linejoin="round" paint-order="stroke">' +
        valueMarkup +
        "</text>"
      );
    }
    return (
      '<text class="price-map-label" x="' +
      cx.toFixed(1) +
      '" y="' +
      cy.toFixed(1) +
      '" text-anchor="middle" font-size="9" fill="#1c1a17" stroke="#fffdf8" stroke-width="2.5"' +
      ' stroke-linejoin="round" paint-order="stroke"><tspan x="' +
      cx.toFixed(1) +
      '" dy="-0.35em">' +
      escapeHtml(stem) +
      '</tspan><tspan class="price-map-value" x="' +
      cx.toFixed(1) +
      '" dy="1.15em" font-size="10" font-weight="700">' +
      valueMarkup +
      "</tspan></text>"
    );
  }

  function legendSvg(range, top) {
    var barX = 24;
    var barW = 160;
    var textY = top + 34;
    var lowText = range ? String(Math.round(range[0])) : "-";
    var highText = range ? String(Math.round(range[1])) : "-";
    return (
      '<defs><linearGradient id="price-map-gradient" x1="0" x2="1" y1="0" y2="0">' +
      '<stop offset="0" stop-color="rgb(' + LOW_FILL.join(",") + ')"/>' +
      '<stop offset="1" stop-color="rgb(' + HIGH_FILL.join(",") + ')"/>' +
      "</linearGradient></defs>" +
      '<rect x="' + barX + '" y="' + (top + 8) + '" width="' + barW +
      '" height="10" rx="3" fill="url(#price-map-gradient)"/>' +
      '<text x="' + barX + '" y="' + textY + '" font-size="10" fill="#5f574e">' + lowText + "</text>" +
      '<text x="' + (barX + barW) + '" y="' + textY +
      '" font-size="10" fill="#5f574e" text-anchor="end">' + highText + "</text>" +
      '<text x="' + (barX + barW + 12) + '" y="' + (top + 17) + '" font-size="11" fill="#1c1a17">' +
      escapeHtml(metricLabel()) + "坪単価（万円/坪）</text>" +
      '<text x="' + (barX + barW + 12) + '" y="' + textY + '" font-size="10" fill="#5f574e">＊' +
      lowSampleCount + "件未満は参考値 ／ グレーはデータなし</text>"
    );
  }

  function syncToolbar() {
    [
      ["button[data-map-kind]", "data-map-kind", mapKind],
      ["button[data-map-metric]", "data-map-metric", mapMetric],
    ].forEach(function (group) {
      Array.prototype.forEach.call(document.querySelectorAll(group[0]), function (btn) {
        var active = btn.getAttribute(group[1]) === group[2];
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    });
  }

  function updateCaption(prefs) {
    if (!mapCaption) return;
    mapCaption.textContent =
      (KIND_LABELS[mapKind] || KIND_LABELS.ward) +
      "・" +
      metricLabel() +
      "坪単価（万円/坪）／ " +
      (prefsAreEmpty(prefs) ? "希望条件なし" : "希望条件に合う物件だけで計算") +
      (selectedWard ? " ／ " + selectedWard + "で絞り込み中" : "") +
      (selectedTown ? " ／ " + selectedTown : "");
  }

  function ringsOf(geometry) {
    if (!geometry) return [];
    if (geometry.type === "Polygon") return geometry.coordinates || [];
    if (geometry.type === "MultiPolygon") {
      var rings = [];
      (geometry.coordinates || []).forEach(function (poly) {
        (poly || []).forEach(function (ring) {
          rings.push(ring);
        });
      });
      return rings;
    }
    return [];
  }

  function renderMap(stats) {
    if (!mapMount || !geojson) return;
    var width = MAP_WIDTH;
    var height = MAP_HEIGHT;
    var pad = 18;
    var features = (geojson.features || []).filter(function (feature) {
      var name = (feature.properties || {}).name || "";
      var kind = classify(name);
      if (mapKind === "ward") return kind === "ward";
      return kind === "city" || kind === "other";
    });
    var points = [];
    features.forEach(function (feature) {
      if (mapKind === "city" && classify((feature.properties || {}).name || "") !== "city") {
        return;
      }
      ringsOf(feature.geometry).forEach(function (ring) {
        ring.forEach(function (pair) {
          points.push(pair);
        });
      });
    });
    if (!points.length) return;
    var lons = points.map(function (p) {
      return p[0];
    });
    var lats = points.map(function (p) {
      return p[1];
    });
    var minLon = Math.min.apply(null, lons);
    var maxLon = Math.max.apply(null, lons);
    var minLat = Math.min.apply(null, lats);
    var maxLat = Math.max.apply(null, lats);
    var lonScale = Math.cos((((minLat + maxLat) / 2) * Math.PI) / 180);
    var spanX = Math.max((maxLon - minLon) * lonScale, 1e-9);
    var spanY = Math.max(maxLat - minLat, 1e-9);
    var scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanY);
    var offsetX = pad + (width - pad * 2 - spanX * scale) / 2;
    var offsetY = pad + (height - pad * 2 - spanY * scale) / 2;
    function project(lon, lat) {
      return [offsetX + (lon - minLon) * lonScale * scale, offsetY + (maxLat - lat) * scale];
    }
    var values = [];
    features.forEach(function (feature) {
      var name = (feature.properties || {}).name || "";
      var stat = stats[name];
      var value = stat ? (mapMetric === "median" ? stat.median_man : stat.mean_man) : null;
      if (value != null && classify(name) === mapKind) values.push(value);
    });
    var vmin = values.length ? Math.min.apply(null, values) : 0;
    var vmax = values.length ? Math.max.apply(null, values) : 1;
    if (vmin === vmax) vmax = vmin + 1;
    var totalHeight = height + LEGEND_HEIGHT;
    var parts = [
      '<svg class="price-map-svg" viewBox="0 0 ' +
        width +
        " " +
        totalHeight +
        '" role="img" aria-label="東京の' +
        escapeHtml(metricLabel()) +
        '坪単価マップ" style="width:100%;height:auto;max-width:760px">',
      '<rect x="0" y="0" width="' + width + '" height="' + totalHeight + '" fill="#fffdf8" rx="16"/>',
    ];
    features.forEach(function (feature) {
      var name = (feature.properties || {}).name || "";
      var kind = classify(name);
      var stat = stats[name] || {};
      var value = mapMetric === "median" ? stat.median_man : stat.mean_man;
      var count = stat.priced_count || 0;
      var monitored = kind === mapKind;
      var title =
        name +
        " " +
        metricLabel() +
        " " +
        (value == null ? "データなし" : Math.round(value) + "万円/坪") +
        " / " +
        count +
        "件";
      var path = ringsOf(feature.geometry)
        .map(function (ring) {
          return (
            ring
              .map(function (pair, index) {
                var xy = project(pair[0], pair[1]);
                return (index ? "L" : "M") + xy[0].toFixed(1) + "," + xy[1].toFixed(1);
              })
              .join(" ") + " Z"
          );
        })
        .join(" ");
      var fill = !monitored || value == null ? NO_DATA_FILL : colorFor(value, vmin, vmax);
      parts.push(
        '<g class="price-map-area' +
          (selectedWard === name ? " is-selected" : "") +
          '" data-ward="' +
          escapeHtml(name) +
          '" data-clickable="' +
          (monitored ? "true" : "false") +
          '" data-map-title="' +
          escapeHtml(title) +
          '"><path d="' +
          path +
          '" fill="' +
          fill +
          '" stroke="#fffdf8" stroke-width="1.1"></path>'
      );
      if (monitored) {
        var rings = ringsOf(feature.geometry);
        var largest = rings.sort(function (a, b) {
          return b.length - a.length;
        })[0] || [];
        var cx = 0;
        var cy = 0;
        largest.forEach(function (pair) {
          var xy = project(pair[0], pair[1]);
          cx += xy[0];
          cy += xy[1];
        });
        if (largest.length) {
          cx /= largest.length;
          cy /= largest.length;
        }
        var short = name.replace("市", "").replace("区", "");
        parts.push(
          '<text class="price-map-label" x="' +
            cx.toFixed(1) +
            '" y="' +
            cy.toFixed(1) +
            '" text-anchor="middle" font-size="9" fill="#1c1a17" stroke="#fffdf8" stroke-width="2.5"' +
            ' stroke-linejoin="round" paint-order="stroke"><tspan x="' +
            cx.toFixed(1) +
            '" dy="-0.35em">' +
            escapeHtml(short) +
            '</tspan><tspan class="price-map-value" x="' +
            cx.toFixed(1) +
            '" dy="1.15em" font-size="10" font-weight="700">' +
            valueText(value, count) +
            "</tspan></text>"
        );
      }
      parts.push("</g>");
    });
    parts.push(legendSvg(values.length ? [vmin, vmax] : null, height));
    parts.push("</svg>");
    mapMount.innerHTML = parts.join("");
  }

  function renderTownMap(stats, townStats) {
    if (!mapMount || !selectedWard) return;
    var code = areaCodes[selectedWard] || "";
    var collection = townGeo[code];
    if (!collection) return;
    var width = MAP_WIDTH;
    var height = MAP_HEIGHT;
    var pad = 18;
    var features = collection.features || [];
    var geoNames = features.map(function (feature) {
      return (feature.properties || {}).name || "";
    });
    var extraTowns = extraTownStats(townStats || {}, geoNames);
    var points = [];
    features.forEach(function (feature) {
      ringsOf(feature.geometry).forEach(function (ring) {
        ring.forEach(function (pair) {
          points.push(pair);
        });
      });
    });
    Object.keys(extraTowns).forEach(function (town) {
      var pair = labelPointFor(code, town);
      if (pair) points.push(pair);
    });
    if (!points.length) return;
    var lons = points.map(function (p) { return p[0]; });
    var lats = points.map(function (p) { return p[1]; });
    var minLon = Math.min.apply(null, lons);
    var maxLon = Math.max.apply(null, lons);
    var minLat = Math.min.apply(null, lats);
    var maxLat = Math.max.apply(null, lats);
    var lonScale = Math.cos((((minLat + maxLat) / 2) * Math.PI) / 180);
    var spanX = Math.max((maxLon - minLon) * lonScale, 1e-9);
    var spanY = Math.max(maxLat - minLat, 1e-9);
    var scale = Math.min((width - pad * 2) / spanX, (height - pad * 2) / spanY);
    var offsetX = pad + (width - pad * 2 - spanX * scale) / 2;
    var offsetY = pad + (height - pad * 2 - spanY * scale) / 2;
    function project(lon, lat) {
      return [offsetX + (lon - minLon) * lonScale * scale, offsetY + (maxLat - lat) * scale];
    }
    var values = [];
    Object.keys(stats).forEach(function (town) {
      var stat = stats[town];
      var value = mapMetric === "median" ? stat.median_man : stat.mean_man;
      if (value != null) values.push(value);
    });
    Object.keys(extraTowns).forEach(function (town) {
      var stat = extraTowns[town];
      var value = mapMetric === "median" ? stat.median_man : stat.mean_man;
      if (value != null) values.push(value);
    });
    var vmin = values.length ? Math.min.apply(null, values) : 0;
    var vmax = values.length ? Math.max.apply(null, values) : 1;
    if (vmin === vmax) vmax = vmin + 1;
    var totalHeight = height + LEGEND_HEIGHT;
    var parts = [
      '<svg class="price-map-svg" viewBox="0 0 ' + width + " " + totalHeight +
        '" role="img" aria-label="' + escapeHtml(selectedWard) + 'の町坪単価マップ" style="width:100%;height:auto;max-width:760px">',
      '<rect x="0" y="0" width="' + width + '" height="' + totalHeight + '" fill="#fffdf8" rx="16"/>',
    ];
    var grouped = {};
    var groupOrder = [];
    features.forEach(function (feature) {
      var name = (feature.properties || {}).name || "";
      var stat = stats[name] || {};
      var stem = stat.label || townStem(name) || name;
      if (!grouped[stem]) {
        grouped[stem] = [];
        groupOrder.push(stem);
      }
      grouped[stem].push(feature);
    });
    var labels = [];
    groupOrder.forEach(function (stem) {
      var townFeatures = grouped[stem];
      var labelXs = [];
      var labelYs = [];
      var labelValue = null;
      var labelCount = 0;
      var groupFilter = stem;
      townFeatures.forEach(function (feature) {
        var name = (feature.properties || {}).name || "";
        var stat = stats[name] || {};
        var value = mapMetric === "median" ? stat.median_man : stat.mean_man;
        var count = stat.priced_count || 0;
        var rings = ringsOf(feature.geometry);
        var path = rings
          .map(function (ring) {
            return ring.map(function (pair, ringIndex) {
              var xy = project(pair[0], pair[1]);
              return (ringIndex ? "L" : "M") + xy[0].toFixed(1) + "," + xy[1].toFixed(1);
            }).join(" ") + " Z";
          })
          .join(" ");
        var fill = value == null ? NO_DATA_FILL : colorFor(value, vmin, vmax);
        var townLabel = stat.label || stem || name;
        var title = townLabel + " " + metricLabel() + " " +
          (value == null ? "データなし" : Math.round(value) + "万円/坪") + " / " + count + "件";
        var filterTown = stat.filterTown || townLabel;
        groupFilter = filterTown || groupFilter;
        rings.forEach(function (ring) {
          ring.forEach(function (pair) {
            var xy = project(pair[0], pair[1]);
            labelXs.push(xy[0]);
            labelYs.push(xy[1]);
          });
        });
        if (value != null) {
          labelValue = value;
          labelCount = count;
        }
        parts.push(
          '<g class="price-map-area' + (selectedTown === filterTown ? " is-selected" : "") +
            '" data-town="' + escapeHtml(name) +
            '" data-filter-town="' + escapeHtml(filterTown) +
            '" data-clickable="true" data-map-title="' + escapeHtml(title) +
            '"><path d="' + path +
            '" fill="' + fill + '" stroke="' + fill + '" stroke-width="0.8"></path></g>'
        );
      });
      if (labelValue != null && labelXs.length) {
        var cx = 0;
        var cy = 0;
        labelXs.forEach(function (x) { cx += x; });
        labelYs.forEach(function (y) { cy += y; });
        cx /= labelXs.length;
        cy /= labelYs.length;
        labels.push(
          townLabelMarkup(
            cx,
            cy,
            stem,
            labelValue,
            labelCount,
            selectedTown === stem || selectedTown === groupFilter
          )
        );
      }
    });
    Object.keys(extraTowns).forEach(function (town) {
      var pair = labelPointFor(code, town);
      var stat = extraTowns[town] || {};
      var value = mapMetric === "median" ? stat.median_man : stat.mean_man;
      var count = stat.priced_count || 0;
      if (!pair || value == null) return;
      var xy = project(pair[0], pair[1]);
      var title = town + " " + metricLabel() + " " + Math.round(value) + "万円/坪 / " + count + "件";
      parts.push(
        '<g class="price-map-area' + (selectedTown === town ? " is-selected" : "") +
          '" data-town="' + escapeHtml(town) +
          '" data-filter-town="' + escapeHtml(town) +
          '" data-clickable="true" data-map-title="' + escapeHtml(title) +
          '"><circle cx="' + xy[0].toFixed(1) + '" cy="' + xy[1].toFixed(1) +
          '" r="11" fill="' + colorFor(value, vmin, vmax) +
          '" stroke="#1c1a17" stroke-width="0.8"></circle></g>'
      );
      labels.push(
        townLabelMarkup(xy[0], xy[1], town, value, count, selectedTown === town)
      );
    });
    labels.forEach(function (label) {
      parts.push(label);
    });
    parts.push(legendSvg(values.length ? [vmin, vmax] : null, height));
    parts.push("</svg>");
    mapMount.innerHTML = parts.join("");
  }

  function renderTownTable(stats) {
    if (!townTable) return;
    if (!selectedWard) {
      townTable.innerHTML = "";
      if (townSource) townSource.hidden = true;
      return;
    }
    if (townSource) townSource.hidden = false;
    var rows = townTableRows(stats);
    rows.sort(function (a, b) {
      var left = mapMetric === "median" ? a.stat.median_man : a.stat.mean_man;
      var right = mapMetric === "median" ? b.stat.median_man : b.stat.mean_man;
      if (left == null && right == null) return a.town < b.town ? -1 : 1;
      if (left == null) return 1;
      if (right == null) return -1;
      return right - left;
    });
    var body = rows.map(function (row) {
      var value = mapMetric === "median" ? row.stat.median_man : row.stat.mean_man;
      var mark = row.stat.priced_count < lowSampleCount ? "＊" : "";
      return "<tr><td>" + escapeHtml(row.town) + "</td><td>" +
        (value == null ? "-" : Math.round(value) + mark) + "</td><td>" +
        row.stat.priced_count + "</td></tr>";
    }).join("");
    townTable.innerHTML =
      "<p class=\"sub\">" + escapeHtml(selectedWard) +
      "の町です。地図の数字は万円/坪です。町にカーソルを合わせるかタップすると町名が出ます。同じ町の丁目はまとめています。2020年境界にない町は代表点に数字を出します。件数の少ない町は参考値です。</p>" +
      "<div class=\"table-wrap\"><table class=\"simple-table\"><thead><tr><th>町</th><th>" +
      escapeHtml(metricLabel()) + "（万円/坪）</th><th>件数</th></tr></thead><tbody>" +
      body + "</tbody></table></div>";
  }

  function showDetail(ward, stats) {
    if (!mapDetail) return;
    var stat = stats[ward];
    if (!stat) {
      mapDetail.textContent = ward + " は条件に合う掲載がありません。";
      return;
    }
    mapDetail.textContent =
      ward +
      " 平均 " +
      (stat.mean_man == null ? "-" : Math.round(stat.mean_man) + "万円/坪") +
      " ／ 中央値 " +
      (stat.median_man == null ? "-" : Math.round(stat.median_man) + "万円/坪") +
      " ／ " +
      stat.priced_count +
      "件" +
      (stat.priced_count < lowSampleCount ? "（" + lowSampleCount + "件未満のため参考値）" : "");
  }

  function resetMapDetail() {
    if (!mapDetail) return;
    mapDetail.textContent = "地図の数字は万円/坪です。町にカーソルを合わせると町名が出ます。タップすると中央値と件数も出ます。";
  }

  function refreshMap() {
    hideMapTooltip();
    var prefs = currentPrefs();
    var stats = aggregate(prefs);
    syncToolbar();
    updateCaption(prefs);
    if (selectedWard && townGeo[areaCodes[selectedWard] || ""]) {
      var collection = townGeo[areaCodes[selectedWard] || ""] || {};
      var geoNames = (collection.features || []).map(function (feature) {
        return (feature.properties || {}).name || "";
      });
      var townStats = aggregateTowns(prefs, selectedWard, geoNames);
      var displayStats = resolveTownDisplay(townStats, geoNames);
      renderTownMap(displayStats, townStats);
      renderTownTable(townStats);
      if (selectedTown && townStats[selectedTown]) {
        showDetail(selectedTown, townStats);
      } else if (mapDetail) {
        mapDetail.textContent = selectedWard + "の町です。数字は" + metricLabel() + "坪単価です。";
      }
      return;
    }
    renderTownTable({});
    renderMap(stats);
    if (selectedWard) showDetail(selectedWard, stats);
  }

  function openTownMap(ward) {
    var code = areaCodes[ward] || "";
    selectedWard = ward;
    selectedTown = "";
    document.dispatchEvent(new CustomEvent("suumo-map-ward", { detail: { ward: ward, town: "" } }));
    if (!code) {
      refreshMap();
      return;
    }
    if (townGeo[code]) {
      refreshMap();
      return;
    }
    if (mapDetail) mapDetail.textContent = ward + "の町を読み込み中です。";
    fetchJson("data/towns/" + code + ".json")
      .then(function (collection) {
        townGeo[code] = collection;
        refreshMap();
      })
      .catch(function () {
        if (mapDetail) mapDetail.textContent = ward + "の町境界を読み込めませんでした。";
        refreshMap();
      });
  }

  function loadWatchlist() {
    var items = readJson(WATCHLIST_KEY, []);
    return Array.isArray(items) ? items : [];
  }

  function saveWatchlist(items) {
    writeJson(WATCHLIST_KEY, items);
  }

  function toggleWatch(listing) {
    var items = loadWatchlist();
    var index = items.findIndex(function (item) {
      return item.id === listing.id;
    });
    if (index >= 0) items.splice(index, 1);
    else items.push(listing);
    saveWatchlist(items);
    renderWatchlist();
    markWatchButtons();
  }

  function markWatchButtons() {
    var ids = {};
    loadWatchlist().forEach(function (item) {
      ids[item.id] = true;
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-watch-id]"), function (btn) {
      var id = btn.getAttribute("data-watch-id");
      btn.textContent = ids[id] ? "保存済" : "保存";
      btn.setAttribute("aria-pressed", ids[id] ? "true" : "false");
    });
  }

  function currentListingFinder() {
    var byId = {};
    var bySuumoKey = {};
    listings.forEach(function (item) {
      byId[item.listing_id] = item;
      var key = suumoKey(item.url);
      if (key) bySuumoKey[key] = item;
    });
    return function (saved) {
      return byId[saved.id] || bySuumoKey[saved.id] || bySuumoKey[suumoKey(saved.url)] || null;
    };
  }

  function trailText(trail) {
    return (Array.isArray(trail) ? trail : [])
      .map(function (point) {
        return (point && point.day) + " " + (point && point.price) + "万円";
      })
      .join(" → ");
  }

  function watchCardHtml(saved, current) {
    var price = current && current.price_man != null ? current.price_man + "万円" : "掲載なし";
    var href = safeListingUrl((current && current.url) || saved.url);
    var link = href
      ? ' <a href="' + escapeHtml(href) + '" target="_blank" rel="noopener">SUUMO</a>'
      : "";
    return (
      '<article class="listing-card"><p class="pick-meta">' +
      escapeHtml(saved.ward || "") +
      "</p><h3>" +
      escapeHtml(saved.name || saved.id) +
      "</h3><p>最新 " +
      escapeHtml(price) +
      link +
      '</p><p class="sub">' +
      escapeHtml(trailText(saved.trail) || "価格推移は保存後の閲覧から記録します") +
      '</p><button type="button" data-watch-id="' +
      escapeHtml(saved.id) +
      '">保存済</button></article>'
    );
  }

  function renderWatchlist() {
    var mount = document.getElementById("watch-list");
    var empty = document.getElementById("watch-empty");
    if (!mount) return;
    var items = loadWatchlist();
    var findCurrent = currentListingFinder();
    mount.innerHTML = items
      .map(function (saved) {
        return watchCardHtml(saved, findCurrent(saved));
      })
      .join("");
    if (empty) empty.hidden = items.length > 0;
    markWatchButtons();
  }

  function followCurrentListing(saved, current) {
    var changed = false;
    if (current.listing_id && saved.id !== current.listing_id) {
      saved.id = current.listing_id;
      changed = true;
    }
    if (current.url && saved.url !== current.url) {
      saved.url = current.url;
      changed = true;
    }
    return changed;
  }

  function recordTrailPoint(saved, current) {
    if (current.price_man == null || !snapshotDate) return false;
    saved.trail = Array.isArray(saved.trail) ? saved.trail : [];
    var last = saved.trail[saved.trail.length - 1];
    if (!last || last.day !== snapshotDate) {
      saved.trail.push({ day: snapshotDate, price: current.price_man });
      return true;
    }
    if (last.price !== current.price_man) {
      last.price = current.price_man;
      return true;
    }
    return false;
  }

  function updateWatchTrails() {
    var items = loadWatchlist();
    var findCurrent = currentListingFinder();
    var changed = false;
    items.forEach(function (saved) {
      var current = findCurrent(saved);
      if (!current) return;
      if (followCurrentListing(saved, current)) changed = true;
      if (recordTrailPoint(saved, current)) changed = true;
    });
    var seen = {};
    var unique = items.filter(function (saved) {
      if (seen[saved.id]) return false;
      seen[saved.id] = true;
      return true;
    });
    if (changed || unique.length !== items.length) saveWatchlist(unique);
  }

  function listingById(id) {
    for (var i = 0; i < listings.length; i += 1) {
      if (listings[i].listing_id === id) return listings[i];
    }
    return null;
  }

  function readLastSeen() {
    var value = "";
    try {
      value = localStorage.getItem(LAST_SEEN_KEY) || "";
    } catch (err) {
      value = "";
    }
    return ISO_DATE_PATTERN.test(value) ? value : "";
  }

  function renderVisitBanner(previousPrices) {
    var banner = document.getElementById("visit-banner");
    var text = document.getElementById("visit-banner-text");
    if (!banner || !text) return;
    var lastSeen = readLastSeen();
    if (!lastSeen || !snapshotDate || lastSeen >= snapshotDate || !previousPrices) {
      banner.hidden = true;
      return;
    }
    var prefs = currentPrefs();
    var drops = listings.filter(function (item) {
      var oldPrice = previousPrices[item.listing_id];
      if (oldPrice == null || oldPrice <= 0 || item.price_man == null) return false;
      if (item.price_man >= oldPrice) return false;
      if (((oldPrice - item.price_man) / oldPrice) * 100 >= suspectPct) return false;
      return listingMatchesPrefs(item, prefs);
    });
    if (!drops.length) {
      banner.hidden = true;
      return;
    }
    banner.hidden = false;
    text.textContent =
      "前回見た " + lastSeen + " 以降、希望条件に合う値下げが " + drops.length + "件あります。";
  }

  function rememberVisit() {
    if (!snapshotDate) return;
    try {
      localStorage.setItem(LAST_SEEN_KEY, snapshotDate);
    } catch (err) {
      /* ignore */
    }
  }

  function fetchJson(path) {
    return fetch(path, { cache: "no-store" }).then(function (response) {
      if (!response.ok) throw new Error(path);
      return response.json();
    });
  }

  document.addEventListener("click", function (event) {
    var watchBtn = event.target.closest("[data-watch-id]");
    if (watchBtn) {
      var id = watchBtn.getAttribute("data-watch-id");
      var listing = listingById(id);
      var saved = loadWatchlist().find(function (item) {
        return item.id === id;
      });
      toggleWatch({
        id: id,
        name: (listing && listing.name) || (saved && saved.name) || id,
        ward: (listing && listing.ward) || (saved && saved.ward) || "",
        url: (listing && listing.url) || (saved && saved.url) || "",
        trail: (saved && saved.trail) || [],
      });
      updateWatchTrails();
      renderWatchlist();
      return;
    }
    var area = event.target.closest(".price-map-area");
    if (area && area.getAttribute("data-clickable") === "true") {
      var town = area.getAttribute("data-town") || "";
      if (town) {
        var filterTown = area.getAttribute("data-filter-town") || townStem(town);
        selectedTown = filterTown;
        document.dispatchEvent(
          new CustomEvent("suumo-map-ward", {
            detail: { ward: selectedWard, town: filterTown },
          })
        );
        refreshMap();
      } else {
        openTownMap(area.getAttribute("data-ward") || "");
      }
    }
  });

  Array.prototype.forEach.call(document.querySelectorAll("button[data-map-kind]"), function (btn) {
    btn.addEventListener("click", function () {
      mapKind = btn.getAttribute("data-map-kind") || "ward";
      selectedWard = "";
      selectedTown = "";
      resetMapDetail();
      document.dispatchEvent(new CustomEvent("suumo-map-ward", { detail: { ward: "" } }));
      refreshMap();
    });
  });
  Array.prototype.forEach.call(document.querySelectorAll("button[data-map-metric]"), function (btn) {
    btn.addEventListener("click", function () {
      mapMetric = btn.getAttribute("data-map-metric") || "mean";
      refreshMap();
    });
  });
  var clearWard = document.getElementById("map-clear-ward");
  if (clearWard) {
    clearWard.addEventListener("click", function () {
      selectedWard = "";
      selectedTown = "";
      resetMapDetail();
      document.dispatchEvent(new CustomEvent("suumo-map-ward", { detail: { ward: "", town: "" } }));
      refreshMap();
    });
  }

  function hideMapTooltip() {
    if (!mapTooltip) return;
    mapTooltip.hidden = true;
    mapTooltip.textContent = "";
  }

  function mapAreaTitle(area) {
    var titled = area.getAttribute("data-map-title");
    if (titled) return titled;
    var titleNode = area.querySelector("title");
    return titleNode ? titleNode.textContent || "" : "";
  }

  function showMapTooltip(area, event) {
    if (!mapTooltip || !mapRoot) return;
    var text = mapAreaTitle(area);
    if (!text) {
      hideMapTooltip();
      return;
    }
    mapTooltip.hidden = false;
    mapTooltip.textContent = text;
    var rootBox = mapRoot.getBoundingClientRect();
    var tipBox = mapTooltip.getBoundingClientRect();
    var left = event.clientX - rootBox.left + 12;
    var top = event.clientY - rootBox.top + 12;
    if (left + tipBox.width > rootBox.width - 8) {
      left = event.clientX - rootBox.left - tipBox.width - 8;
    }
    if (top + tipBox.height > rootBox.height - 8) {
      top = event.clientY - rootBox.top - tipBox.height - 8;
    }
    mapTooltip.style.left = Math.max(8, left) + "px";
    mapTooltip.style.top = Math.max(8, top) + "px";
  }

  if (mapMount) {
    mapMount.addEventListener("pointermove", function (event) {
      var area = event.target.closest(".price-map-area");
      if (!area || !mapMount.contains(area)) {
        hideMapTooltip();
        return;
      }
      showMapTooltip(area, event);
    });
    mapMount.addEventListener("pointerleave", hideMapTooltip);
    mapMount.addEventListener("pointerdown", function (event) {
      var area = event.target.closest(".price-map-area");
      if (!area || !mapMount.contains(area)) return;
      showMapTooltip(area, event);
    });
  }

  document.addEventListener("suumo-prefs-changed", function () {
    refreshMap();
    markWatchButtons();
  });
  document.addEventListener("suumo-listings-rendered", function () {
    markWatchButtons();
  });

  Promise.all([
    fetchJson("data/listings_index.json"),
    fetchJson("data/tokyo_municipalities.geojson"),
    fetchJson("data/town_label_points.json").catch(function () {
      return { points: {} };
    }),
  ])
    .then(function (payloads) {
      listings = payloads[0].listings || [];
      snapshotDate = payloads[0].snapshot_date || snapshotDate;
      geojson = payloads[1];
      townLabelPoints = (payloads[2] && payloads[2].points) || {};
      updateWatchTrails();
      renderWatchlist();
      refreshMap();
      var lastSeen = readLastSeen();
      if (lastSeen && snapshotDate && lastSeen < snapshotDate) {
        return fetchJson("data/listings_index_" + lastSeen + ".json")
          .then(function (previous) {
            renderVisitBanner(previous.prices || {});
          })
          .catch(function () {
            renderVisitBanner(null);
          });
      }
      renderVisitBanner(null);
      return null;
    })
    .then(function () {
      rememberVisit();
    })
    .catch(function () {
      if (mapDetail) mapDetail.textContent = "地図データを読み込めませんでした。";
    });
})();
