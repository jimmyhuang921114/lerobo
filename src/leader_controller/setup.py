from setuptools import find_packages, setup

package_name = 'leader_controller'

setup(
    name=package_name,
    version='0.0.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='jimmy',
    maintainer_email='jimmyjimmyhuang1114@gmail.com',
    description='TODO: Package description',
    license='TODO: License declaration',
    extras_require={
        'test': [
            'pytest',
        ],
    },
    entry_points={
        'console_scripts': [
            'leader_publisher = leader_controller.leader_publisher:main',
            'follower_receiver = leader_controller.follower_receiver:main',
            'record_isaaclab = leader_controller.record_isaaclab:main',
        ],
    },
)
