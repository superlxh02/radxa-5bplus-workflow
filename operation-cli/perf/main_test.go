package main

import (
	"reflect"
	"testing"
)

func TestHoistGlobalFlags(t *testing.T) {
	tests := []struct {
		name string
		in   []string
		want []string
	}{
		{
			name: "bool after command",
			in:   []string{"doctor", "--json"},
			want: []string{"--json", "doctor"},
		},
		{
			name: "value after target",
			in:   []string{"strace", "--pid", "1234", "--timeout", "30s"},
			want: []string{"--timeout", "30s", "strace", "--pid", "1234"},
		},
		{
			name: "equals form",
			in:   []string{"jobs", "--host=10.0.0.2"},
			want: []string{"--host=10.0.0.2", "jobs"},
		},
		{
			name: "keep flags before command",
			in:   []string{"--json", "doctor"},
			want: []string{"--json", "doctor"},
		},
		{
			name: "do not hoist after separator",
			in:   []string{"perf", "record", "--", "prog", "--json"},
			want: []string{"perf", "record", "--", "prog", "--json"},
		},
		{
			name: "unknown flag stays",
			in:   []string{"report", "--summary", "x"},
			want: []string{"report", "--summary", "x"},
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			if got := hoistGlobalFlags(tt.in); !reflect.DeepEqual(got, tt.want) {
				t.Fatalf("hoistGlobalFlags(%v) = %v, want %v", tt.in, got, tt.want)
			}
		})
	}
}
