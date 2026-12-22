# NIST and TestU01 Libraries
Repo containing an automatic procedure to run the NIST test suite, TestU01, the IID validation and the correlation tests with creation of a final analysis Excel report

## Components and versions
- `nist_tests/`: NIST STS 2.1.2, imported unchanged in the commit tagged `nist-sts-2.1.2`, plus our changes
  (non-interactive command line, OpenMP, faster counting with byte-identical output). See `nist_tests/README.MD`.
- `rap_testu01/`: our TestU01 runner. TestU01 1.2.3 itself is downloaded by CMake at a fixed upstream commit.
- `external/IID_validation`: git submodule with the IID validation procedure (NIST SP 800-90B permutation tests),
  pinned to a release of IID_validation (currently v1.1.0). The tests run with its compiled Rust backend.
- `correlation_tests/`: correlations between the bits of the same nibble and of consecutive nibbles, and occurrences of
  the bit patterns: C++ port of the MATLAB code by Massimo Caccia. See `correlation_tests/README.md`.
- `report_generator/`: builds the final Excel report.

## Installation
Requirements: gcc, make, cmake >= 3.22, git, rsync, Python >= 3.11 with venv, and access to github.com
(TestU01 and the IID_validation submodule are downloaded during the installation).
The Rust core of IID_validation is compiled during the installation: if Rust is not installed, a temporary
toolchain is downloaded automatically (internet access needed). If `python3` is older than 3.11, choose another
interpreter with `PYTHON=python3.11 ./install.sh`.

Navigate with the terminal into the test_suites directory and run the following commands to automatically compile the NIST and TestU01 libraries and to move them in /usr/local/bin/

```
git submodule update --init
./install.sh
```

Run `install.sh` as your normal user, **not** with `sudo`: it asks for the password only when it copies the
files into /usr/local/bin. Running it again is safe (TestU01 is not downloaded again).
If an older installation was run with `sudo`, it may have left files owned by root that `install.sh` cannot
overwrite ("Permission denied"). Give them back to your user first:

```
sudo chown -R $USER:$USER test_lib /usr/local/bin/test_lib
```

The generated executables will be moved into /usr/local/bin/test_lib/ and will have the following structure:

```
/usr/local/bin/test_lib
    ├── nist/
    │   ├── assess
    │   ├── run_nist_tests.sh
    │   └── templates/
    ├── IID_validation/
    ├── testu01
    ├── correlation
    ├── report_generator
    ├── raptests
    ├── run_iid.sh
    ├── run_correlation.sh
    └── runtests.sh
```

`install.sh` also creates the link `/usr/local/bin/raptests -> /usr/local/bin/test_lib/raptests`, so the
`raptests` command is available from any folder.

## Running the tests
Set the workspace to be the folder where you want the results to be generated.
There must be a folder called "binaries" or "bins" containing the binaries in the workspace.

To run the tests, run the following command from the workspace:

```
raptests
```
As the tests will take a lot of time, they are started in the background (with nohup) and keep running after
you log out. The tests do not use the graphical display, so the SSH session can be closed at any time, also with
X11 forwarding enabled (e.g. in MobaXterm). Progress is logged in `output_logs/`
(`tail -f output_logs/runtests.log`) and the Excel report is written to the workspace at the end. `raptests -f`
runs the tests in the foreground instead, `raptests -h` shows the help. Starting `raptests` again in a folder
where the tests are still running is refused.

To identify the run, e.g. with the board ID, give it a label:

```
raptests -l 2546_012
```

The label is put at the start of the report name (`2546_012_<folder>_report.xlsx`, or `<folder>_report.xlsx`
without a label) and in its Info sheet. The name has no date, which is in the Info sheet: creating the report
again in the same folder replaces it.

### Info sheet
The first sheet of the report, "Info", records where and how the report was made, so that it can be identified
also after it is copied or renamed:
- the label, the full path of the workspace, the server and the user;
- when the tests started and finished, and their duration;
- the versions of test_suites, IID_validation, NIST STS and TestU01 (from `test_lib/VERSION`, written by
  `install.sh`);
- the main parameters: NIST stream length and number of streams, IID backend, symbols and permutations,
  number of TestU01 sets;
- the tested files, with their size, SHA-256 and IID seed (with the seed, the Rust backend of IID_validation
  repeats exactly the same permutations).

The structure of the folders, at the end of the tests, will be as follows:

```
main_workspace/
    ├── binaries/ (or bins/)
    │   ├── binary1
    │   └── binary2
    ├── nist_results/
    │   └── $NISTFOLDER/
    │       ├── etc/
    │       └── etc2/
    ├── set_n/
    │   ├── xx-crush-tests.txt
    │   └── alphabit-results.txt
    ├── rabbit_results/
    │   ├── file1.txt
    │   ├── file2.txt
    │   └── filexx..
    ├── correlation_results/
    │   ├── file1.txt
    │   ├── file2.txt
    │   └── filexx..
    ├── output_logs/
    │   ├── runtests.log
    │   └── ...
    └── report.xlsx
```

The folder "nist_results" is generated automatically by the script.
Each "set_n" folder is generated automatically based on the number of binary files to test (one set corresponds to 20 files), and will contain 96 crush test .txt files (one for each test) and an alphabit-results.txt.
The "rabbit_results" is generated automatically and will contain one .txt file for each binary file tested, and so will "correlation_results".

The report excel will be generated automatically at the end of the tests.
The "output_logs" folder contains the logs of each test suite (`runtests.log`, `nist.log`, `testu01.log`, `iid.log`,
`correlation.log`)
and one IID log per binary file.

The IID tests run up to 5 files at a time, splitting the cores among them (`IID_MAX_JOBS` and `IID_CORES`
change these numbers); the NIST tests run one file per core (`NIST_CORES`, see `nist_tests/README.MD`), and so
do the TestU01 Rabbit tests (`TESTU01_CORES`) and the correlation tests (`CORRELATION_CORES`), which take about one
second per file. When two runs share the server, give each one half of the cores,
e.g. `NIST_CORES=32 IID_CORES=32 TESTU01_CORES=32 raptests`.

Each $NISTFOLDER contains the results of a specific binary file.
