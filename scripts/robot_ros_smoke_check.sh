#!/usr/bin/env bash
set -eo pipefail

ROS_SETUP="${ROS_SETUP:-/opt/ros/foxy/setup.bash}"
WS_SETUP="${WS_SETUP:-$HOME/go2_ws/install/setup.bash}"

if [[ ! -f "${ROS_SETUP}" ]]; then
  echo "[error] missing ROS setup script: ${ROS_SETUP}" >&2
  exit 1
fi

if [[ ! -f "${WS_SETUP}" ]]; then
  echo "[error] missing workspace setup script: ${WS_SETUP}" >&2
  exit 1
fi

# Some ROS setup scripts are not compatible with nounset mode.
source "${ROS_SETUP}"
source "${WS_SETUP}"

echo "[check] ROS_DISTRO=${ROS_DISTRO:-unknown}"
echo "[check] lowstate sample:"
if ros2 topic echo -n 1 /lowstate >/tmp/lowstate_sample.log 2>/tmp/lowstate_sample.err; then
  cat /tmp/lowstate_sample.log
else
  echo "[warn] -n not supported or no quick sample; falling back to timeout capture"
  timeout 5 ros2 topic echo /lowstate | sed -n '1,40p' || true
fi

echo "[check] sport request endpoints:"
ros2 topic info /api/sport/request -v

echo "[check] sport response endpoints:"
ros2 topic info /api/sport/response -v

echo "[check] done"
