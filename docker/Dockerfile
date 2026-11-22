FROM ros:jazzy-ros-base

ARG WORK_UID=1000
ARG WORK_GID=1000

RUN apt-get update && apt-get install -y --no-install-recommends \
        python3-venv \
        ros-jazzy-rmw-cyclonedds-cpp \
        sudo \
    && rm -rf /var/lib/apt/lists/* \
    && (getent group "$WORK_GID" >/dev/null || groupadd --gid "$WORK_GID" work) \
    && if [ "$(id -u ubuntu 2>/dev/null)" = "$WORK_UID" ]; then \
        usermod --login work --home /home/work --move-home --gid "$WORK_GID" ubuntu; \
    else \
        useradd --create-home --shell /bin/bash --uid "$WORK_UID" --gid "$WORK_GID" work; \
    fi \
    && install -d -o work -g "$WORK_GID" /workspace \
    && printf 'work ALL=(ALL:ALL) NOPASSWD: ALL\n' > /etc/sudoers.d/work \
    && chmod 0440 /etc/sudoers.d/work \
    && visudo -cf /etc/sudoers.d/work

# Jazzy and LeRobot use Python 3.12. Expose ROS's system Python packages in the venv.
RUN python3 -m venv --system-site-packages /opt/lerobot-venv \
    && /opt/lerobot-venv/bin/python -m pip install --no-cache-dir 'lerobot[feetech]' \
    && /ros_entrypoint.sh /opt/lerobot-venv/bin/python -c \
        'import rclpy; from sensor_msgs.msg import JointState; from lerobot.motors import Motor, MotorNormMode'

# Use the overlapping setuptools range required by LeRobot and ROS's colcon.
RUN /opt/lerobot-venv/bin/python -m pip install --no-cache-dir 'setuptools>=71,<80' \
    && /opt/lerobot-venv/bin/python -m pip check

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && /opt/lerobot-venv/bin/python -m pip install --no-cache-dir 'lerobot[dataset]' 'setuptools>=71,<80' \
    && /opt/lerobot-venv/bin/python -m pip check

ENV PATH="/opt/lerobot-venv/bin:${PATH}" \
    HOME=/home/work \
    RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
USER work
WORKDIR /workspace
CMD ["bash"]
