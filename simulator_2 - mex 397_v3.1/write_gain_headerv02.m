function write_gain_headerv02 (output_filename, table,VarNam )

  output_unit = fopen ( output_filename, 'wt' );

  if ( output_unit < 0 ) 
    fprintf ( 1, '\n' );
    fprintf ( 1, 'R8MAT_WRITE - Error!\n' );
    fprintf ( 1, '  Could not open the output file.\n' );
    error ( 'R8MAT_WRITE - Error!' );
  end

m=size(table,2);
n=size(table,1);
% fprintf (output_unit, 'float k_w_acc4[%d]=\n{\n', n );
for k=1:m
%     if k==1
       fprintf (output_unit, 'float %s[%d]=\n{\n', VarNam{k},n );
%     elseif k==2
%         fprintf (output_unit, 'float ki_w_acc4[%d]=\n{\n', n );  
%     elseif k==3
%         fprintf (output_unit, 'float k_i_acc4[%d]=\n{\n', n ); 
%     end
    for j = 1 : n
        for i = k : k
          fprintf (output_unit,'%g,',table(j,i));
        end
        fprintf (output_unit,'\n');
    end
%     if k==1
      fprintf (output_unit, '};\n' );
%     elseif k==2
%       fprintf (output_unit, '};\n' );
%     elseif k==3
%       fprintf (output_unit, '};\n' );
%     end

end

  fclose (output_unit);

  return
end
