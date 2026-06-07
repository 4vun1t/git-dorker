from setuptools import setup

setup(
    name="gitdorker",
    version="1.0.0",
    description="Multi-engine dorking tool for exposed .git and .env files",
    author="gitdorker",
    py_modules=["gitdorker"],
    python_requires=">=3.8",
    install_requires=[
        "requests>=2.28",
        "beautifulsoup4>=4.11",
        "cloudscraper>=1.2",
        "lxml>=4.9",
    ],
    entry_points={
        "console_scripts": [
            "gitdorker=gitdorker:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "Environment :: Console",
        "Intended Audience :: Information Technology",
    ],
)
