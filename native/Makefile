CXX ?= c++
CXXFLAGS ?= -O1 -std=c++17 -Wall -Wextra
OCCT_INCLUDE ?= /usr/include/opencascade
OCCT_LIBS = TKHLR TKFillet TKOffset TKBool TKBO TKPrim TKMesh TKDESTL TKDESTEP TKDEIGES TKDE TKXSBase TKShHealing TKTopAlgo TKBRep TKGeomAlgo TKGeomBase TKG3d TKG2d TKMath TKernel
ifdef OCCT_VERSION
LDLIBS += $(foreach name,$(OCCT_LIBS),-l:lib$(name).so.$(OCCT_VERSION))
else
LDLIBS += $(addprefix -l,$(OCCT_LIBS))
endif

../bin/step-tool: step-tool.cpp exchange.hxx operations.hxx feature_profiles.hxx feature_elements.hxx finish.hxx assembly.hxx pick_mesh.hxx mesh_gap.hxx motion.hxx sheet.hxx layout.hxx mate.hxx replace.hxx compare.hxx probe.hxx projection.hxx section.hxx Makefile
	$(CXX) $(CXXFLAGS) -isystem $(OCCT_INCLUDE) $< $(LDLIBS) -o $@.new
	chmod 755 $@.new
	mv $@.new $@
