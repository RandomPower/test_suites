"""
Parser for TESTU01, NIST, IID and correlation test outputs.
Checks if random bit streams are compliant by analyzing test results.
Generates an Excel report with categorized results.
"""

import getpass
import json
import os
import re
import math
import socket
import statistics
import sys
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple, Optional

import natsort
import xlsxwriter

from crush_lut import crush_test_iterations, crush_subtests_per_iteration


# ============================================================================
# CONSTANTS
# ============================================================================

# Paths
NIST_PATH = 'nist_results/'
NIST_SUBDIR = '/AlgorithmTesting/finalAnalysisReport.txt'
RABBIT_PATH = 'rabbit_results/'
IID_PATH = 'iid_results/'
CORRELATION_PATH = 'correlation_results/'
RUN_INFO_PATH = 'output_logs/run_info.txt'
RUNTESTS_LOG_PATH = 'output_logs/runtests.log'
BINARIES_DIRS = ('binaries', 'bins')
# Folder of the installed test suite, with the VERSION file written by install.sh
DEFAULT_TEST_LIB = '/usr/local/bin/test_lib'

# Test result markers
FAILED_NIST_MARKER = '*'
INTRO_FAILED_TESTS = '       Test                          p-value\n'
END_FAILED_TESTS = ' ----------------------------------------------\n'
PASSED_TESTS = ' All tests were passed\n'

# Statistical constants
NIST_SIGMA_THRESHOLD = 3.18
NIST_EXPECTATION_RATE = 0.99
NIST_FAILURE_RATE = 0.01
CORRELATION_Z_THRESHOLD = 3
SIGN_TEST_CL = 0.99

# Correlation tests: key in the result file, header of the column
CORRELATION_STREAM_TESTS = (('lag1_z', 'Lag 1'), ('lag4_z', 'Lag 4'), ('xored_z', 'Lag 1 after XOR'))
CORRELATION_INTRA_TESTS = (('intra_b1b2_z', 'b1-b2'), ('intra_b2b3_z', 'b2-b3'), ('intra_b3b4_z', 'b3-b4'))
CORRELATION_INTER_TESTS = (('inter_b1_z', 'b1'), ('inter_b2_z', 'b2'), ('inter_b3_z', 'b3'), ('inter_b4_z', 'b4'))
NIBBLE_PATTERNS = tuple(f'{n:04b}' for n in range(16))

# Excel formatting
EXCEL_COL_WIDTH = 15


# ============================================================================
# DATA STRUCTURES
# ============================================================================

class TestResult:
    """Container for test results"""
    def __init__(self):
        self.failed_details = ''
        self.failed_count = 0
        self.failed_names = ''
        
        # NIST-specific
        self.bad_fails_details = ''
        self.bad_fails_count = 0
        
        # IID-specific
        self.iid_validation = None
        self.min_entropy = None


# ============================================================================
# NIST TEST PARSING
# ============================================================================

def parse_nist_results() -> Dict[str, TestResult]:
    """Parse NIST test results from all directories."""
    if not os.path.isdir(NIST_PATH):
        return {}
    
    results = {}
    nist_dirs = os.listdir(NIST_PATH)
    
    for nist_dir in nist_dirs:
        filepath = os.path.join(NIST_PATH, nist_dir, NIST_SUBDIR.lstrip('/'))
        if not os.path.isfile(filepath):
            continue
            
        with open(filepath, 'r') as f:
            lines = f.readlines()
            
        # Extract bin name from file
        bin_name = lines[3].split('/')[-1].split('.')[0] if len(lines) > 3 else nist_dir
        
        result = TestResult()
        
        for line in lines:
            if FAILED_NIST_MARKER in line:
                test_name = line.split(' ')[-1].strip() + '; '
                result.failed_names += test_name
                
                # Check if failure is within statistical fluctuations
                if _is_nist_failure_acceptable(line):
                    result.failed_details += '\t ' + line
                    result.failed_count += 1
                else:
                    # Critical failure - discard bin
                    result.bad_fails_details += '\t ' + line
                    result.bad_fails_count += 1
        
        results[bin_name] = result
    
    return results


def _is_nist_failure_acceptable(line: str) -> bool:
    """
    Check if a NIST failure is within acceptable statistical fluctuations.
    Returns True if acceptable, False if critical.
    """
    matches = re.findall(r'(\d+)\s*/\s*(\d+)', line)
    if not matches:
        return True
    
    num_str, den_str = matches[-1]
    num = int(num_str)
    den = int(den_str)
    
    expectation = den * NIST_EXPECTATION_RATE
    sigma = math.sqrt(den * NIST_EXPECTATION_RATE * NIST_FAILURE_RATE)
    
    lower_bound = expectation - sigma * NIST_SIGMA_THRESHOLD - 2
    upper_bound = expectation + sigma * NIST_SIGMA_THRESHOLD + 2
    
    return lower_bound <= num <= upper_bound


# ============================================================================
# RABBIT TEST PARSING
# ============================================================================

def parse_rabbit_results() -> Dict[str, TestResult]:
    """Parse Rabbit test results from all files."""
    if not os.path.isdir(RABBIT_PATH):
        return {}
    
    results = {}
    file_list = [f for f in Path(RABBIT_PATH).iterdir() if f.is_file()]
    
    for filepath in file_list:
        with open(filepath, 'r') as f:
            lines = f.readlines()
        
        # Extract bin name
        bin_name = lines[9].split('/')[-1].split('.')[0] if len(lines) > 9 else filepath.stem
        
        result = TestResult()
        result.failed_details, result.failed_count, result.failed_names = \
            _parse_test_failures(lines)
        
        results[bin_name] = result
    
    return results


# ============================================================================
# IID TEST PARSING
# ============================================================================

def parse_iid_results() -> Dict[str, TestResult]:
    """Parse IID test results from all directories."""
    if not os.path.isdir(IID_PATH):
        return {}
    
    results = {}
    iid_dirs = os.listdir(IID_PATH)
    
    for iid_dir in iid_dirs:
        bin_name = iid_dir.split('@')[0]
        log_path = os.path.join(IID_PATH, iid_dir, f'{iid_dir}.log')
        
        if not os.path.isfile(log_path):
            continue
        
        result = TestResult()
        
        with open(log_path, 'r') as f:
            for line in f:
                if "IID assumption validated" in line:
                    result.iid_validation = "VALIDATED"
                elif "IID assumption rejected" in line:
                    result.iid_validation = "REJECTED"
                elif "RaP min-entropy" in line:
                    result.min_entropy = line.split("INFO     ")[-1]
        
        results[bin_name] = result
    
    return results


# ============================================================================
# CORRELATION TEST PARSING
# ============================================================================

def parse_correlation_results() -> Dict[str, Dict[str, float]]:
    """Parse the results of the correlation tests, in natural order of the file names."""
    if not os.path.isdir(CORRELATION_PATH):
        return {}
    paths = natsort.natsorted(Path(CORRELATION_PATH).glob('*.txt'), key=lambda path: path.stem)
    return {path.stem: {key: float(value) for key, value in read_key_values(str(path)).items()} for path in paths}


# ============================================================================
# CRUSH & ALPHABIT TEST PARSING
# ============================================================================

def parse_crush_results(set_dir: str) -> Tuple[List[TestResult], int]:
    """
    Parse Crush test results from a set directory.
    Returns list of test results and total failure count.
    """
    file_pattern = r'([0-9]|).-output-crush-multi.txt'
    file_list = [f for f in os.listdir(set_dir) if re.match(file_pattern, f)]
    file_list = natsort.natsorted(file_list)
    
    results = []
    total_failures = 0
    
    for filename in file_list:
        filepath = os.path.join(set_dir, filename)
        with open(filepath, 'r') as f:
            lines = f.readlines()
        
        result = TestResult()
        result.failed_details, result.failed_count, result.failed_names = \
            _parse_test_failures(lines)
        
        results.append(result)
        total_failures += result.failed_count
    
    return results, total_failures


def parse_alphabit_results(set_dir: str) -> TestResult:
    """Parse Alphabit test results from a set directory."""
    filepath = os.path.join(set_dir, 'alphabit-output.txt')
    
    if not os.path.isfile(filepath):
        return TestResult()
    
    with open(filepath, 'r') as f:
        lines = f.readlines()
    
    result = TestResult()
    # Alphabit uses 5 spaces as separator instead of 6
    result.failed_details, result.failed_count, result.failed_names = \
        _parse_test_failures(lines, separator='     ')
    
    return result


def _parse_test_failures(lines: List[str], separator: str = '      ') -> Tuple[str, int, str]:
    """
    Generic parser for test failures from TestU01 output format.
    Returns: (failed_details, failed_count, failed_names)
    
    Args:
        lines: Output file lines
        separator: String of spaces separating test name from p-value (default: 6 spaces)
    """
    if PASSED_TESTS in lines:
        return '', 0, ''
    
    try:
        index = lines.index(INTRO_FAILED_TESTS)
    except ValueError:
        return '', 0, ''
    
    failed_details = ''
    failed_count = 0
    failed_names = ''
    
    index += 2
    
    while index < len(lines) and lines[index] != END_FAILED_TESTS:
        line = lines[index]
        # Split by whitespace gap to preserve full test name
        test_name = line.split(separator)[0] + '; '
        
        failed_names += test_name
        failed_details += '\t ' + line
        failed_count += 1
        index += 1
    
    return failed_details, failed_count, failed_names


# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================

def deduplicate_test_names(failed_names: str) -> str:
    """
    Deduplicate test names and show count for repeated tests.
    Input: "MaxOft, t = 20; MaxOft, t = 20; MaxOft AD, t = 20; MaxOft AD, t = 20;"
    Output: "MaxOft, t = 20 (2x); MaxOft AD, t = 20 (2x)"
    """
    if not failed_names:
        return ''
    
    # Split by semicolon and clean up
    tests = [t.strip() for t in failed_names.split(';') if t.strip()]
    
    # Count occurrences
    test_counts = {}
    for test in tests:
        test_counts[test] = test_counts.get(test, 0) + 1
    
    # Format output
    result = []
    for test, count in test_counts.items():
        if count > 1:
            result.append(f"{test} ({count}x)")
        else:
            result.append(test)
    
    return '; '.join(result)


# ============================================================================
# RESULT CATEGORIZATION
# ============================================================================

def categorize_bin_results(bins: Dict[str, Dict[str, TestResult]]) -> Dict[str, int]:
    """
    Categorize bins into Gold, Silver, Bronze, and Discarded.
    """
    counts = {'gold': 0, 'silver': 0, 'bronze': 0, 'discarded': 0}
    
    for bin_name, tests in bins.items():
        nist = tests['Nist']
        rabbit = tests['Rabbit']
        
        # Gold: no failures at all
        if not nist.bad_fails_count and not nist.failed_count and not rabbit.failed_count:
            counts['gold'] += 1
        
        # Silver: 1 NIST statistical fail OR 1 Rabbit fail
        elif (not nist.bad_fails_count and nist.failed_count == 1 and not rabbit.failed_count) or \
             (not nist.bad_fails_count and not nist.failed_count and rabbit.failed_count == 1):
            counts['silver'] += 1
        
        # Bronze: 2 NIST statistical fails OR (1 NIST + 1 Rabbit)
        elif (not nist.bad_fails_count and nist.failed_count == 2 and not rabbit.failed_count) or \
             (not nist.bad_fails_count and nist.failed_count == 1 and rabbit.failed_count == 1):
            counts['bronze'] += 1
        
        # Discarded: everything else
        else:
            counts['discarded'] += 1
    
    return counts


def categorize_set_result(crush_failures: int, alphabit_failures: int) -> str:
    """Categorize a set based on Crush and Alphabit failures."""
    if crush_failures == 0 and alphabit_failures == 0:
        return 'Golden'
    elif crush_failures < 6 and alphabit_failures == 0:
        return 'Silver'
    elif crush_failures < 6 and alphabit_failures == 1:
        return 'Bronze'
    else:
        return 'Discarded'


# ============================================================================
# EXCEL REPORT GENERATION
# ============================================================================

def create_excel_formats(workbook: xlsxwriter.Workbook) -> Dict[str, xlsxwriter.format.Format]:
    """Create and return all Excel cell formats."""
    return {
        'merge': workbook.add_format({
            'bold': 1,
            'border': 1,
            'align': 'center',
            'valign': 'vcenter',
            'font_color': 'blue',
            'font_size': 13
        }),
        'title': workbook.add_format({
            'bold': 1,
            'border': 1,
            'align': 'center',
            'valign': 'vcenter'
        }),
        'results': workbook.add_format({
            'bold': 1,
            'align': 'center',
            'valign': 'vcenter',
            'font_color': 'red'
        }),
        'z': workbook.add_format({'num_format': '0.00'}),
        'z_failed': workbook.add_format({'num_format': '0.00', 'bold': 1, 'font_color': 'red'}),
        'passed': workbook.add_format({'align': 'center'}),
        'failed': workbook.add_format({'align': 'center', 'bold': 1, 'font_color': 'red'}),
        'percent': workbook.add_format({'num_format': '0.0000'}),
        'small_percent': workbook.add_format({'num_format': '0.000000'}),
        'count': workbook.add_format({'num_format': '#,##0'}),
        'note': workbook.add_format({'italic': 1, 'font_color': '#595959'})
    }


def write_nist_rabbit_sheet(worksheet: xlsxwriter.worksheet.Worksheet,
                            bins: Dict[str, Dict[str, TestResult]],
                            formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the NIST & Rabbit results worksheet."""
    # Header
    worksheet.merge_range(0, 0, 0, 5, 'NIST & RABBIT', formats['merge'])
    
    # Column setup
    worksheet.set_column(0, 5, EXCEL_COL_WIDTH)
    headers = ['File', 'NIST Failed Tests', 'NIST Bad Fails', 
               'NIST Stat. Fails', 'Rabbit Failed Tests', 'Rabbit']
    
    for col, header in enumerate(headers):
        worksheet.write(1, col, header, formats['title'])
    
    # Data rows
    for row, (bin_name, tests) in enumerate(bins.items(), start=2):
        worksheet.write(row, 0, bin_name)
        worksheet.write(row, 1, tests['Nist'].failed_names)
        worksheet.write(row, 2, tests['Nist'].bad_fails_count)
        worksheet.write(row, 3, tests['Nist'].failed_count)
        worksheet.write(row, 4, tests['Rabbit'].failed_names)
        worksheet.write(row, 5, tests['Rabbit'].failed_count)
    
    # Summary statistics
    counts = categorize_bin_results(bins)
    
    summary_row = 5
    worksheet.write(summary_row, 8, 'BIN RESULTS:', formats['results'])
    worksheet.write(summary_row + 1, 8, 'Golden:', formats['results'])
    worksheet.write(summary_row + 2, 8, 'Silver:', formats['results'])
    worksheet.write(summary_row + 3, 8, 'Bronze:', formats['results'])
    worksheet.write(summary_row + 4, 8, 'Discarded:', formats['results'])
    worksheet.write(summary_row + 5, 8, 'TOTAL:', formats['results'])
    
    worksheet.write(summary_row + 1, 9, counts['gold'])
    worksheet.write(summary_row + 2, 9, counts['silver'])
    worksheet.write(summary_row + 3, 9, counts['bronze'])
    worksheet.write(summary_row + 4, 9, counts['discarded'])
    worksheet.write(summary_row + 5, 9, sum(counts.values()))


def write_detailed_analysis_sheet(worksheet: xlsxwriter.worksheet.Worksheet,
                                  set_dirs: List[str],
                                  formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the detailed analysis worksheet with intelligent test summaries."""
    for i, set_dir in enumerate(set_dirs):
        start_col = i * 7
        
        # Header
        worksheet.merge_range(0, start_col, 0, start_col + 6, 
                            f'Set {i + 1} - Crush & Alphabit', formats['merge'])
        
        # Column headers
        worksheet.write(1, start_col, 'Test ID', formats['title'])
        worksheet.write(1, start_col + 1, 'Iterations', formats['title'])
        worksheet.write(1, start_col + 2, 'Subtests', formats['title'])
        worksheet.write(1, start_col + 3, 'Failures', formats['title'])
        worksheet.write(1, start_col + 4, 'Rate %', formats['title'])
        worksheet.write(1, start_col + 5, 'Status', formats['title'])
        worksheet.write(1, start_col + 6, 'Failed Tests (unique)', formats['title'])
        
        worksheet.set_column(start_col, start_col, 10)
        worksheet.set_column(start_col + 1, start_col + 3, 12)
        worksheet.set_column(start_col + 4, start_col + 4, 10)
        worksheet.set_column(start_col + 5, start_col + 5, 15)
        worksheet.set_column(start_col + 6, start_col + 6, 30)
        
        # Parse results
        crush_results, total_crush_failures = parse_crush_results(set_dir)
        alphabit_result = parse_alphabit_results(set_dir)
        
        # Analyze and write Crush results
        for j, result in enumerate(crush_results):
            row = j + 2
            test_id = j + 1
            iterations = crush_test_iterations.get(test_id, 1)
            subtests_per_iteration = crush_subtests_per_iteration.get(test_id, 1)
            
            # Calculate metrics
            if isinstance(iterations, int) and iterations > 0:
                total_possible_failures = iterations * subtests_per_iteration
                
                if total_possible_failures > 0:
                    failure_rate = (result.failed_count / total_possible_failures) * 100
                else:
                    # All tests passed (subtests_per_iteration might be 0 for passed tests)
                    failure_rate = 0.0
                
                # Determine status
                if result.failed_count == 0:
                    status = 'PASSED'
                elif failure_rate >= 80:
                    status = 'CRITICAL'
                elif failure_rate >= 50:
                    status = 'HIGH'
                elif failure_rate >= 20:
                    status = 'MEDIUM'
                else:
                    status = 'LOW'
            else:
                failure_rate = 0
                status = 'N/A'
            
            # Deduplicate test names
            unique_tests = deduplicate_test_names(result.failed_names)
            
            worksheet.write(row, start_col, test_id)
            worksheet.write(row, start_col + 1, iterations)
            worksheet.write(row, start_col + 2, subtests_per_iteration)
            worksheet.write(row, start_col + 3, result.failed_count)
            worksheet.write(row, start_col + 4, f'{failure_rate:.1f}%')
            worksheet.write(row, start_col + 5, status)
            worksheet.write(row, start_col + 6, unique_tests)
        
        # Alphabit analysis
        end_row = len(crush_results) + 2
        worksheet.write(end_row + 1, start_col, 'Alphabit', formats['title'])
        worksheet.write(end_row + 1, start_col + 3, alphabit_result.failed_count)
        
        if alphabit_result.failed_count == 0:
            alphabit_status = 'PASSED'
        elif alphabit_result.failed_count == 1:
            alphabit_status = 'WARNING'
        else:
            alphabit_status = 'FAILED'
        
        worksheet.write(end_row + 1, start_col + 5, alphabit_status)
        
        # Deduplicated Alphabit failures
        unique_alphabit = deduplicate_test_names(alphabit_result.failed_names)
        worksheet.write(end_row + 1, start_col + 6, unique_alphabit)
        
        # Overall summary
        worksheet.write(end_row + 3, start_col, 'OVERALL', formats['results'])
        worksheet.write(end_row + 3, start_col + 1, 'Crush Total:', formats['results'])
        worksheet.write(end_row + 3, start_col + 3, total_crush_failures)
        
        category = categorize_set_result(total_crush_failures, alphabit_result.failed_count)
        worksheet.write(end_row + 4, start_col + 1, 'Category:', formats['results'])
        worksheet.write(end_row + 4, start_col + 3, category, formats['results'])


def write_iid_sheet(worksheet: xlsxwriter.worksheet.Worksheet,
                   bins: Dict[str, Dict[str, TestResult]],
                   formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the IID Details worksheet."""
    # Headers
    worksheet.set_column(0, 2, EXCEL_COL_WIDTH)
    worksheet.write(0, 0, 'File', formats['title'])
    worksheet.write(0, 1, 'IID', formats['title'])
    worksheet.write(0, 2, 'Min Entropy', formats['title'])
    
    # Data rows
    for row, (bin_name, tests) in enumerate(bins.items(), start=1):
        worksheet.write(row, 0, bin_name)
        
        iid = tests.get('IID')
        if iid and iid.iid_validation is not None:
            worksheet.write(row, 1, iid.iid_validation)
            worksheet.write(row, 2, iid.min_entropy or '')
        else:
            worksheet.write(row, 1, "No IID test performed")


# ============================================================================
# CORRELATION SHEETS
# ============================================================================

def write_z(worksheet: xlsxwriter.worksheet.Worksheet, row: int, col: int, z: float,
            formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write a z-score, in red when it is over the threshold."""
    worksheet.write_number(row, col, z, formats['z_failed' if abs(z) > CORRELATION_Z_THRESHOLD else 'z'])


def write_status(worksheet: xlsxwriter.worksheet.Worksheet, row: int, col: int, status: str, failed: bool,
                 formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the result of a test, in red when it is failed."""
    worksheet.write_string(row, col, status, formats['failed' if failed else 'passed'])


def z_score_chart(workbook: xlsxwriter.Workbook, sheet: str, title: str, columns: List[Tuple[str, int]],
                  first_row: int, last_row: int) -> xlsxwriter.chart.Chart:
    """Line chart of the z-scores of each file, one series for each (name, column)."""
    chart = workbook.add_chart({'type': 'line'})
    for (name, col), color in zip(columns, ('#0072BD', '#D62728', '#2CA02C', '#9467BD')):
        chart.add_series({
            'name': name,
            'categories': [sheet, first_row, 0, last_row, 0],
            'values': [sheet, first_row, col, last_row, col],
            'line': {'color': color, 'width': 1.25},
            'marker': {'type': 'circle', 'size': 5, 'border': {'color': color}, 'fill': {'color': color}},
        })
    chart.set_title({'name': title, 'name_font': {'size': 13}, 'overlay': False})
    # The horizontal axis is drawn at z = 0
    chart.set_x_axis({'name': 'File no.', 'label_position': 'low', 'major_tick_mark': 'none',
                      'line': {'color': 'red', 'width': 1.5, 'dash_type': 'dash'}})
    chart.set_y_axis({'name': 'Autocorr z-score', 'num_format': '0.0',
                      'major_gridlines': {'visible': True, 'line': {'color': '#D9D9D9', 'width': 0.75}}})
    chart.set_legend({'none': True} if len(columns) == 1 else {'position': 'top'})
    # Wider when there are many files, to keep the points apart
    chart.set_size({'width': min(max(640, 14 * (last_row - first_row + 1)), 1600), 'height': 380})
    return chart


def deviation_chart(workbook: xlsxwriter.Workbook, title: str, x_name: str, y_name: str, categories: List,
                    values: List, errors: List, highest: float) -> xlsxwriter.chart.Chart:
    """
    Bar chart of the deviations from the expected occurrences, with their error bars.
    highest is the largest distance from zero of the end of an error bar.
    """
    # Excel does not consider the error bars when it chooses the limits of the axis
    magnitude = 10 ** math.floor(math.log10(highest)) if highest > 0 else 1
    limit = magnitude * next(factor for factor in (1, 2, 4, 6, 8, 10) if factor * magnitude >= highest)
    chart = workbook.add_chart({'type': 'column'})
    error_range = '=' + xlsxwriter.utility.xl_range_formula(*errors)
    chart.add_series({
        'categories': categories,
        'values': values,
        'fill': {'color': '#0072BD'},
        'gap': 60,
        'y_error_bars': {'type': 'custom', 'plus_values': error_range, 'minus_values': error_range,
                         'line': {'color': '#404040', 'width': 1}},
    })
    chart.set_title({'name': title, 'name_font': {'size': 13}, 'overlay': False})
    chart.set_x_axis({'name': x_name, 'label_position': 'low', 'major_tick_mark': 'none',
                      'line': {'color': '#404040', 'width': 1}})
    chart.set_y_axis({'name': y_name, 'num_format': '0.0#####',
                      'min': -limit, 'max': limit, 'major_unit': limit / 4,
                      'major_gridlines': {'visible': True, 'line': {'color': '#D9D9D9', 'width': 0.75}}})
    chart.set_legend({'none': True})
    chart.set_size({'width': 640, 'height': 380})
    return chart


def write_correlation_sheet(workbook: xlsxwriter.Workbook,
                            results: Dict[str, Dict[str, float]],
                            formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """
    Write the Correlation worksheet: autocorrelation z-scores, one row per file, and their charts.
    The charts are on the right of the table, so that their position does not depend on the number of files.
    """
    sheet = 'Correlation'
    worksheet = workbook.add_worksheet(sheet)
    worksheet.set_column(0, 0, 6)
    worksheet.set_column(1, 1, 22)
    worksheet.set_column(2, 14, 9.5)
    worksheet.freeze_panes(3, 2)

    # Headers
    worksheet.merge_range(0, 0, 0, 1, 'FILE', formats['merge'])
    worksheet.merge_range(0, 2, 0, 7, 'WHOLE BIT STREAM (z-score)', formats['merge'])
    worksheet.merge_range(0, 8, 0, 10, 'INTRANIBBLE (z-score)', formats['merge'])
    worksheet.merge_range(0, 11, 0, 14, 'INTERNIBBLE (z-score)', formats['merge'])
    worksheet.write(1, 0, 'No.', formats['title'])
    worksheet.write(1, 1, 'File', formats['title'])
    columns = {}
    col = 2
    for key, header in CORRELATION_STREAM_TESTS:
        columns[key] = col
        worksheet.write(1, col, header, formats['title'])
        worksheet.write(1, col + 1, 'Status', formats['title'])
        col += 2
    for key, header in CORRELATION_INTRA_TESTS + CORRELATION_INTER_TESTS:
        columns[key] = col
        worksheet.write(1, col, header, formats['title'])
        col += 1
    worksheet.set_column(columns['xored_z'], columns['xored_z'], 16)
    stream_keys = [key for key, _ in CORRELATION_STREAM_TESTS]

    # Combination of all the files, then one row per file. The z-scores of independent files are N(0,1),
    # so their sum divided by sqrt(number of files) is N(0,1) too. It shows a small correlation common
    # to all the files, that no file shows alone
    n_files = len(results)
    rows = [('', 'All files combined',
             {key: sum(result[key] for result in results.values()) / math.sqrt(n_files) for key in columns})]
    rows += [(number, name, result) for number, (name, result) in enumerate(results.items(), start=1)]
    for row, (number, name, result) in enumerate(rows, start=2):
        worksheet.write(row, 0, number, formats['passed'])
        worksheet.write_string(row, 1, name, None if number else formats['title'])
        for key, col in columns.items():
            write_z(worksheet, row, col, result[key], formats)
            if key in stream_keys:
                failed = abs(result[key]) > CORRELATION_Z_THRESHOLD
                write_status(worksheet, row, col + 1, 'Failure' if failed else 'Success', failed, formats)

    row = n_files + 4
    for note in (
        'z = (2 * different - n) / sqrt(n), where different is the number of pairs of bits that differ, out of n. '
        f'z > 0: the bits differ more often than expected. Failure (red): |z| > {CORRELATION_Z_THRESHOLD}.',
        'Nibble = b4 b3 b2 b1, where b1 is the least significant bit. Lag 1 compares all the adjacent bits of the stream '
        '(3/4 in the same nibble, 1/4 across two nibbles), Lag 4 all the bits with the same bit of the next nibble.',
        'Lag 1 after XOR: Lag 1 on the XOR of each nibble with the next one. Intranibble: adjacent bits of the same nibble. '
        'Internibble: a bit and the same bit of the next nibble.',
        'All files combined: sum of the z-scores / sqrt(number of files).',
    ):
        worksheet.write_string(row, 0, note, formats['note'])
        row += 1

    # Charts, one below the other
    first, last = 3, n_files + 2
    charts = (
        ('Autocorrelation of the bit stream', CORRELATION_STREAM_TESTS[:2]),
        ('Autocorrelation of the XORed nibbles', CORRELATION_STREAM_TESTS[2:]),
        ('Intranibble correlation: adjacent bits', CORRELATION_INTRA_TESTS),
        ('Internibble correlation: same bit of consecutive nibbles', CORRELATION_INTER_TESTS),
    )
    for i, (title, tests) in enumerate(charts):
        chart = z_score_chart(workbook, sheet, title, [(header, columns[key]) for key, header in tests], first, last)
        worksheet.insert_chart(3 + i * 20, 16, chart)


def sign_test_limits(n_files: int) -> Tuple[int, int]:
    """
    Lowest and highest number of files with a negative residual compatible with a fair coin: the quantiles
    1 - SIGN_TEST_CL and SIGN_TEST_CL of the binomial distribution (icdf('Binomial', ...) in MATLAB).
    """
    def quantile(probability: float) -> int:
        cumulative = 0
        for k in range(n_files + 1):
            cumulative += math.comb(n_files, k)
            if cumulative / 2 ** n_files >= probability:
                return k
        return n_files
    return quantile(1 - SIGN_TEST_CL), quantile(SIGN_TEST_CL)


def write_bit_patterns_sheet(workbook: xlsxwriter.Workbook,
                             results: Dict[str, Dict[str, float]],
                             formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the Bit Patterns worksheet: occurrences of the nibbles and of the pairs of adjacent bits."""
    sheet = 'Bit Patterns'
    worksheet = workbook.add_worksheet(sheet)
    worksheet.set_column(0, 0, 6)
    worksheet.set_column(1, 1, 22)
    worksheet.set_column(2, 17, 11)
    worksheet.set_column(3, 6, 14)
    n_files = len(results)

    def write_nibble_headers(row: int, left: str, title: str) -> None:
        worksheet.merge_range(row, 0, row, 1, left, formats['merge'])
        worksheet.merge_range(row, 2, row, 17, title, formats['merge'])
        for col, pattern in enumerate(NIBBLE_PATTERNS, start=2):
            worksheet.write_string(row + 1, col, pattern, formats['title'])

    # Sign test: without anomalies, the residuals of a nibble are negative in half of the files
    write_nibble_headers(0, 'ALL FILES', 'NIBBLES b4 b3 b2 b1')
    for row, header in enumerate(('Negative residuals', 'Status', 'Mean deviation (%)', 'Std. deviation (%)'), start=2):
        worksheet.merge_range(row, 0, row, 1, header, formats['title'])
    low, high = sign_test_limits(n_files)
    highest = 0
    for col, pattern in enumerate(NIBBLE_PATTERNS, start=2):
        deviations = [(result[f'count_{pattern}'] / (result['nibbles'] / 16) - 1) * 100 for result in results.values()]
        negative = sum(deviation < 0 for deviation in deviations)
        anomalous = not low <= negative <= high
        mean = statistics.mean(deviations)
        spread = statistics.stdev(deviations) if n_files > 1 else 0
        highest = max(highest, abs(mean) + spread)
        worksheet.write(2, col, negative)
        write_status(worksheet, 3, col, 'Anomalous' if anomalous else 'Normal', anomalous, formats)
        worksheet.write(4, col, mean, formats['percent'])
        worksheet.write(5, col, spread, formats['percent'])

    worksheet.write_string(
        7, 0, f'Negative residuals: number of files, out of {n_files}, where the nibble occurs less than expected. '
        f'Anomalous: less than {low} or more than {high} (binomial distribution with p = 0.5, {SIGN_TEST_CL:.0%} CL).',
        formats['note'])
    worksheet.write_string(
        8, 0, 'Mean and standard deviation, over the files, of the deviation of the occurrences from the expected ones, '
        'in % of the expected ones.', formats['note'])
    worksheet.write_string(
        9, 0, 'Pairs: Deviation = occurrences / N * 100 - 25 and Sigma = sqrt(p * (1 - p) / N) * 100, with p = 1/4 and N the '
        f'number of nibbles of all the files. Red, in the tables: more than {CORRELATION_Z_THRESHOLD} sigma from the '
        'expectation.', formats['note'])

    # Occurrences of the pairs of adjacent bits, all the files together (below the charts)
    charts_row = 11
    pairs_row = charts_row + 20
    worksheet.merge_range(pairs_row, 1, pairs_row, 6, 'PAIRS OF ADJACENT BITS, ALL FILES', formats['merge'])
    for col, header in enumerate(('Bits', 'Pattern', 'Occurrences', 'Deviation (%)', 'Sigma (%)', 'Dev. / sigma'), start=1):
        worksheet.write(pairs_row + 1, col, header, formats['title'])
    total = sum(result['nibbles'] for result in results.values())
    # Deviation and sigma in % of all the nibbles, as DecValFrac - p*100 and StdDV in the MATLAB code
    probability = 1 / 4
    sigma = math.sqrt(probability * (1 - probability) / total) * 100
    highest_pair = 0
    first_pair = row = pairs_row + 2
    # The patterns are written with the most significant bit on the left: b1 is the last character
    for bits, start in (('b2 b1', 2), ('b3 b2', 1), ('b4 b3', 0)):
        for pair in ('00', '01', '10', '11'):
            occurrences = sum(result[f'count_{pattern}'] for result in results.values()
                              for pattern in NIBBLE_PATTERNS if pattern[start:start + 2] == pair)
            deviation = (occurrences / total - probability) * 100
            highest_pair = max(highest_pair, abs(deviation) + sigma)
            # Bits only on the first row of the group: Excel then groups the labels of the chart
            worksheet.write(row, 1, bits if pair == '00' else '')
            worksheet.write_string(row, 2, pair)
            worksheet.write(row, 3, occurrences, formats['count'])
            worksheet.write(row, 4, deviation, formats['small_percent'])
            worksheet.write(row, 5, sigma, formats['small_percent'])
            write_z(worksheet, row, 6, deviation / sigma, formats)
            row += 1

    worksheet.insert_chart(charts_row, 0, deviation_chart(
        workbook, 'Nibbles: mean and standard deviation over the files', 'Nibble (b4 b3 b2 b1)',
        'Deviation from expectation (%)',
        [sheet, 1, 2, 1, 17], [sheet, 4, 2, 4, 17], [sheet, 5, 2, 5, 17], highest))
    worksheet.insert_chart(charts_row, 8, deviation_chart(
        workbook, 'Pairs of adjacent bits, all files (error bars: 1 sigma)', 'Pair of bits',
        'Occurrences (% of the nibbles) - 25',
        [sheet, first_pair, 1, row - 1, 2], [sheet, first_pair, 4, row - 1, 4], [sheet, first_pair, 5, row - 1, 5],
        highest_pair))

    # Occurrences of each nibble in each file, as distance from the expected ones in units of sigma. This table
    # is the last one, so that the position of the rest of the sheet does not depend on the number of files
    row += 1
    write_nibble_headers(row, 'FILE', 'NIBBLES b4 b3 b2 b1: (OCCURRENCES - EXPECTED) / SIGMA')
    worksheet.write(row + 1, 0, 'No.', formats['title'])
    worksheet.write(row + 1, 1, 'File', formats['title'])
    for number, (name, result) in enumerate(results.items(), start=1):
        worksheet.write(row + 1 + number, 0, number, formats['passed'])
        worksheet.write_string(row + 1 + number, 1, name)
        expected = result['nibbles'] / 16
        for col, pattern in enumerate(NIBBLE_PATTERNS, start=2):
            write_z(worksheet, row + 1 + number, col,
                    (result[f'count_{pattern}'] - expected) / math.sqrt(expected * 15 / 16), formats)


# ============================================================================
# RUN INFORMATION (Info sheet)
# ============================================================================

def read_key_values(path: str) -> Dict[str, str]:
    """Read a file of key=value lines (missing file: empty dictionary)."""
    values = {}
    try:
        with open(path, 'r') as f:
            for line in f:
                if '=' in line:
                    key, value = line.rstrip('\n').split('=', 1)
                    values[key.strip()] = value.strip()
    except OSError:
        pass
    return values


def test_lib_dir() -> str:
    """Folder of the installed test suite: the folder of this executable when it is the installed binary."""
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.environ.get('TEST_LIB_DIR', DEFAULT_TEST_LIB)


def read_run_times() -> Tuple[Optional[str], Optional[str]]:
    """Start and end of the tests, from the last run recorded in output_logs/runtests.log."""
    start, end = None, None
    try:
        with open(RUNTESTS_LOG_PATH, 'r') as f:
            for line in f:
                if line.endswith('- Starting runtests.sh\n'):
                    start, end = line.split(' - ')[0], None
                elif line.endswith('- Tests finished\n'):
                    end = line.split(' - ')[0]
    except OSError:
        pass
    return start, end


def find_bin_files() -> List[str]:
    """Paths of the tested .bin files, in natural order."""
    for folder in BINARIES_DIRS:
        if os.path.isdir(folder):
            return natsort.natsorted(os.path.join(folder, f) for f in os.listdir(folder) if f.endswith('.bin'))
    return []


def read_iid_configurations() -> Dict[str, dict]:
    """IID configuration (configuration.json) of the last IID run of each file, by bin name."""
    configs = {}
    if not os.path.isdir(IID_PATH):
        return configs
    # The folders are named <bin name>@<date>_<time>: in sorted order the last run of a file comes last
    for iid_dir in sorted(os.listdir(IID_PATH)):
        try:
            with open(os.path.join(IID_PATH, iid_dir, 'configuration.json'), 'r') as f:
                configs[iid_dir.split('@')[0]] = json.load(f)
        except (OSError, ValueError):
            continue
    return configs


def read_nist_parameters() -> Tuple[Optional[int], Optional[int]]:
    """Stream length and number of streams of the NIST tests, from the freq.txt file of the first file."""
    if not os.path.isdir(NIST_PATH):
        return None, None
    for nist_dir in natsort.natsorted(os.listdir(NIST_PATH)):
        try:
            with open(os.path.join(NIST_PATH, nist_dir, 'AlgorithmTesting', 'freq.txt'), 'r') as f:
                lengths = [int(m.group(1)) for m in re.finditer(r'BITSREAD = (\d+)', f.read())]
        except OSError:
            continue
        if lengths:
            return lengths[0], len(lengths)
    return None, None


def collect_run_info(label: str, report_name: str, n_sets: int) -> Dict[str, object]:
    """Collect everything shown in the Info sheet."""
    try:
        user = getpass.getuser()
    except Exception:
        user = ''
    start, end = read_run_times()
    duration = ''
    if start and end:
        seconds = int((datetime.strptime(end, '%Y-%m-%d %H:%M:%S')
                       - datetime.strptime(start, '%Y-%m-%d %H:%M:%S')).total_seconds())
        duration = f'{seconds // 3600}h {seconds % 3600 // 60:02d}m {seconds % 60:02d}s'
    nist_length, nist_streams = read_nist_parameters()
    iid_configs = read_iid_configurations()
    iid_any = next(iter(iid_configs.values()), {})
    return {
        'run': [
            ('Label', label),
            ('Report', f'{report_name}.xlsx'),
            ('Workspace', os.getcwd()),
            ('Server', socket.gethostname()),
            ('User', user),
            ('Tests started', start or ''),
            ('Tests finished', end or ''),
            ('Duration', duration),
            ('Report created', datetime.now().strftime('%Y-%m-%d %H:%M:%S')),
        ],
        'versions': list(read_key_values(os.path.join(test_lib_dir(), 'VERSION')).items()),
        'parameters': [
            ('NIST stream length (bits)', nist_length if nist_length is not None else ''),
            ('NIST streams per file', nist_streams if nist_streams is not None else ''),
            ('IID backend', iid_any.get('backend', '')),
            ('IID symbols', iid_any.get('nist', {}).get('n_symbols', '')),
            ('IID permutations', iid_any.get('nist', {}).get('n_permutations', '')),
            ('TestU01 sets (Crush and Alphabit)', n_sets),
        ],
        'files': [
            (os.path.basename(path), os.path.getsize(path),
             iid_configs.get(Path(path).stem, {}).get('input_file_digest', ''),
             iid_configs.get(Path(path).stem, {}).get('seed', ''))
            for path in find_bin_files()
        ],
    }


def write_info_sheet(worksheet: xlsxwriter.worksheet.Worksheet,
                     info: Dict[str, object],
                     formats: Dict[str, xlsxwriter.format.Format]) -> None:
    """Write the Info worksheet: label, workspace, times, versions, parameters and tested files."""
    worksheet.set_column(0, 0, 34)
    worksheet.set_column(1, 1, 60)
    worksheet.set_column(2, 3, 25)
    row = 0
    for title, items in (('RUN', info['run']), ('VERSIONS', info['versions']), ('PARAMETERS', info['parameters'])):
        worksheet.merge_range(row, 0, row, 1, title, formats['merge'])
        row += 1
        if not items:
            worksheet.write(row, 0, 'not available')
            row += 1
        for key, value in items:
            worksheet.write(row, 0, key, formats['title'])
            worksheet.write(row, 1, value)
            row += 1
        row += 1

    worksheet.merge_range(row, 0, row, 3, 'TESTED FILES', formats['merge'])
    row += 1
    for col, header in enumerate(('File', 'Size (bytes)', 'SHA-256', 'IID seed')):
        worksheet.write(row, col, header, formats['title'])
    for name, size, digest, seed in info['files']:
        row += 1
        worksheet.write(row, 0, name)
        worksheet.write(row, 1, size)
        worksheet.write(row, 2, digest)
        # Seeds are 64-bit integers: written as text, Excel would round them
        worksheet.write_string(row, 3, str(seed))

# ============================================================================
# MAIN EXECUTION
# ============================================================================

def generate_report() -> None:
    """Main function to generate the complete Excel report."""
    # Generate report filename
    try:
        current_dir = os.getcwd().replace('\\', '/').split('/')[-1] + "_"
    except:
        current_dir = ""
    
    # Optional label given with raptests -l (e.g. the board ID), at the start of the name.
    # No date in the name: the folder name often is a date already, and the Info sheet has the
    # date of the report. Creating the report again in the same folder replaces it.
    label = read_key_values(RUN_INFO_PATH).get('label', '')
    label_prefix = re.sub(r'[^A-Za-z0-9._-]+', '_', label) + '_' if label else ''
    report_name = f'{label_prefix}{current_dir}report'
    
    # Parse all test results
    nist_results = parse_nist_results()
    rabbit_results = parse_rabbit_results()
    iid_results = parse_iid_results()
    correlation_results = parse_correlation_results()
    
    # Combine results by bin
    all_bins = set(nist_results.keys()) | set(rabbit_results.keys()) | set(iid_results.keys())
    bins = {}
    
    for bin_name in all_bins:
        bins[bin_name] = {
            'Nist': nist_results.get(bin_name, TestResult()),
            'Rabbit': rabbit_results.get(bin_name, TestResult()),
            'IID': iid_results.get(bin_name, TestResult())
        }
    
    # Find set directories
    set_dirs = [d for d in os.listdir('.') if d.startswith('set') and os.path.isdir(d)]
    
    # Create Excel workbook
    workbook = xlsxwriter.Workbook(f'{report_name}.xlsx')
    formats = create_excel_formats(workbook)
    
    # Generate worksheets. Info is the first one, so it is the sheet shown when the report is opened
    wrks_info = workbook.add_worksheet('Info')
    write_info_sheet(wrks_info, collect_run_info(label, report_name, len(set_dirs)), formats)

    wrks1 = workbook.add_worksheet('NIST & Rabbit')
    write_nist_rabbit_sheet(wrks1, bins, formats)
    
    if set_dirs:
        wrks_analysis = workbook.add_worksheet('Crush & Alphabit')
        write_detailed_analysis_sheet(wrks_analysis, set_dirs, formats)
    
    wrks3 = workbook.add_worksheet('IID Details')
    write_iid_sheet(wrks3, bins, formats)
    
    if correlation_results:
        write_correlation_sheet(workbook, correlation_results, formats)
        write_bit_patterns_sheet(workbook, correlation_results, formats)
    
    workbook.close()
    print(f"Report generated: {report_name}.xlsx")


if __name__ == '__main__':
    generate_report()