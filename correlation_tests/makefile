CXX ?= g++
CXXFLAGS ?= -O3 -std=c++17 -Wall -Wextra

correlation: correlation.cpp
	$(CXX) $(CXXFLAGS) -o $@ $<

test: correlation
	python3 test_correlation.py

clean:
	rm -f correlation

.PHONY: test clean
