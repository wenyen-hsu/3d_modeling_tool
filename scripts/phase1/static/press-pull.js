(function (root) {
  "use strict";

  const PRESS_PULL_MIN_DISTANCE = 1e-6;

  function parsePressPullDistance(raw) {
    if (typeof raw !== "string" && typeof raw !== "number") return null;
    if (typeof raw === "string" && raw.trim() === "") return null;
    const distance = typeof raw === "number" ? raw : Number(raw);
    return Number.isFinite(distance) && Math.abs(distance) >= PRESS_PULL_MIN_DISTANCE
      ? distance
      : null;
  }

  function validFrameId(id, frames) {
    return Array.isArray(frames)
      && Number.isInteger(id)
      && id >= 0
      && id < frames.length
      && frames[id]
      && frames[id].id === id
      ? id
      : null;
  }

  function finiteVector3(value) {
    return Array.isArray(value)
      && value.length === 3
      && value.every((component) => typeof component === "number" && Number.isFinite(component))
      ? value
      : null;
  }

  function faceIdFromHit(hit, current) {
    const triangle = hit && hit.faceIndex;
    const triangleFaces = current && current.tri_face_ids;
    const indices = current && current.indices;
    if (
      !Array.isArray(triangleFaces)
      || !Array.isArray(indices)
      || indices.length % 3 !== 0
      || triangleFaces.length !== indices.length / 3
      || triangleFaces.some((id) => validFrameId(id, current.face_frames) === null)
      || !Number.isInteger(triangle)
      || triangle < 0
      || triangle >= triangleFaces.length
    ) {
      return null;
    }
    return validFrameId(triangleFaces[triangle], current.face_frames);
  }

  function edgeIdFromHit(hit, current) {
    return validFrameId(hit && hit.object && hit.object.userData && hit.object.userData.edgeId, current && current.edge_frames);
  }

  function choosePickTarget({ edgeHit, faceHit, current, faceOnly = false }) {
    const faceId = faceIdFromHit(faceHit, current);
    if (faceOnly) return faceId === null ? null : { kind: "face", id: faceId };
    const edgeWins = edgeHit && (
      !faceHit
      || (Number.isFinite(edgeHit.distance)
        && Number.isFinite(faceHit.distance)
        && edgeHit.distance < faceHit.distance + 0.02)
    );
    if (edgeWins) {
      const edgeId = edgeIdFromHit(edgeHit, current);
      if (edgeId !== null) return { kind: "edge", id: edgeId };
    }
    return faceId === null ? null : { kind: "face", id: faceId };
  }

  function classifyPointerGesture(pointerDown, pointerUp, threshold = 5) {
    if (
      !pointerDown
      || !pointerUp
      || pointerDown.pointerId !== pointerUp.pointerId
      || pointerDown.button !== 0
      || pointerUp.button !== 0
    ) {
      return { matches: false, dragged: false };
    }
    return {
      matches: true,
      dragged: Math.hypot(pointerUp.clientX - pointerDown.clientX, pointerUp.clientY - pointerDown.clientY) > threshold,
    };
  }

  function buildPressPullCommand({ active, selection, faceFrames, distance, busy = false }) {
    const parsedDistance = parsePressPullDistance(distance);
    if (!active || busy || parsedDistance === null || !selection || selection.kind !== "face") return null;
    const faceId = validFrameId(selection.id, faceFrames);
    if (faceId === null) return null;
    const frame = faceFrames[faceId];
    const near = finiteVector3(frame.centroid);
    const normal = finiteVector3(frame.normal);
    if (!near || !normal || Math.hypot(...normal) === 0) return null;
    return {
      op: "press_pull",
      args: {
        distance: parsedDistance,
        query: { kind: "face", near: [...near], normal: [...normal] },
      },
    };
  }

  root.PressPull = Object.freeze({
    PRESS_PULL_MIN_DISTANCE,
    parsePressPullDistance,
    faceIdFromHit,
    edgeIdFromHit,
    choosePickTarget,
    classifyPointerGesture,
    buildPressPullCommand,
  });
})(window);
