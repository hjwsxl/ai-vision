package state

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"unicode/utf8"
)

// _PC_CASE_SENSITIVE from Darwin's sys/unistd.h.
const pathconfCaseSensitive = 11

// Use each existing parent volume's lookup rules, then apply those rules to
// any missing descendants. Inspect the filesystem spelling of existing names
// first, including Unicode aliases that a simple lower-case conversion misses.
func driverLockPathKey(path string) (string, error) {
	if path == "/" {
		return path, nil
	}
	actual, key := "/", "/"
	missing := false
	var caseSensitive bool
	for _, name := range strings.Split(strings.TrimPrefix(path, "/"), "/") {
		if !missing {
			value, err := syscall.Pathconf(actual, pathconfCaseSensitive)
			if err != nil {
				return "", fmt.Errorf("read filesystem case sensitivity for %s: %w", actual, err)
			}
			if value != 0 && value != 1 {
				return "", fmt.Errorf("unknown filesystem case sensitivity for %s", actual)
			}
			caseSensitive = value == 1
			spelling, err := deploymentEntrySpelling(actual, name)
			if err != nil && !os.IsNotExist(err) {
				return "", err
			}
			missing = os.IsNotExist(err)
			if !missing {
				name = spelling
			}
		}
		if missing && len(name) != utf8.RuneCountInString(name) {
			return "", fmt.Errorf("create the directory first to resolve its filesystem spelling: %s", filepath.Join(actual, name))
		}
		actual = filepath.Join(actual, name)
		if !caseSensitive && len(name) == utf8.RuneCountInString(name) {
			name = strings.ToLower(name)
		}
		key = filepath.Join(key, name)
	}
	return key, nil
}

func deploymentEntrySpelling(parent, name string) (string, error) {
	info, err := os.Stat(filepath.Join(parent, name))
	if err != nil {
		return "", err
	}
	entries, err := os.ReadDir(parent)
	if err != nil {
		return "", err
	}
	for _, entry := range entries {
		if entry.Name() == name {
			return name, nil
		}
	}
	for _, entry := range entries {
		if candidate, err := entry.Info(); err == nil && os.SameFile(info, candidate) {
			return entry.Name(), nil
		}
	}
	return "", fmt.Errorf("filesystem spelling changed for %s", filepath.Join(parent, name))
}
